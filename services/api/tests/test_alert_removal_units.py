"""Unit tests of alert removal (#69, #83): the request schema against the contract's golden
examples, the filter building, the cap and one event per namespace. The routes themselves
run on real Postgres over HTTP in ``tests/api/alerts/test_alerts.py``."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from marshmallow import ValidationError
from skyhaul_api.alerts.routes import (
    BULK_CAP,
    AlertRemoveSchema,
    capped_ids,
    filtered,
    removed_events,
)
from skyhaul_api.realtime.rooms import route
from skyhaul_fleet_core.missions import live_alerts
from sqlalchemy import Select
from sqlalchemy.dialects import postgresql

EXAMPLES = Path(__file__).resolve().parents[3] / "contracts" / "examples" / "api"
REQUESTS = EXAMPLES / "AlertRemoveRequest"


@pytest.mark.parametrize("path", sorted(REQUESTS.glob("*/*.json")), ids=lambda p: p.stem)
def test_the_remove_request_schema_accepts_exactly_the_valid_golden_examples(path: Path) -> None:
    body = json.loads(path.read_text())
    if path.parent.name == "valid":
        AlertRemoveSchema().load(body)
    else:
        with pytest.raises(ValidationError):
            AlertRemoveSchema().load(body)


def _conditions(statement: Select[Any]) -> list[str]:
    """The WHERE conditions, without their bind parameters."""
    where = str(statement.compile(dialect=postgresql.dialect())).split("WHERE ", 1)[1]
    return [condition.split(" %(")[0] for condition in where.split(" AND ")]


def test_every_given_filter_field_is_anded_onto_the_live_rows() -> None:
    assert _conditions(filtered(live_alerts(), drone_id="d-1", severity="CRITICAL", open=True)) == [
        "alerts.deleted_at IS NULL",
        "alerts.cleared_at IS NULL",
        "alerts.drone_id =",
        "alerts.severity =",
    ]
    assert _conditions(filtered(live_alerts(), open=False)) == [
        "alerts.deleted_at IS NULL",
        "alerts.cleared_at IS NOT NULL",
    ]
    assert _conditions(filtered(live_alerts())) == ["alerts.deleted_at IS NULL"]


def test_the_cap_keeps_the_first_500_and_says_whether_more_matched() -> None:
    ids = [uuid.uuid4() for _ in range(BULK_CAP + 1)]
    assert capped_ids(ids) == (ids[:BULK_CAP], True)
    assert capped_ids(ids[:BULK_CAP]) == (ids[:BULK_CAP], False)
    assert capped_ids([]) == ([], False)


def test_a_removal_across_namespaces_sends_one_event_per_namespace_routed_to_it(
    contract: dict[str, Any],
) -> None:
    a1, b1, a2 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    # A staff removal: the fleet namespace u and the admin's own sandbox sba (#111).
    payloads = removed_events([(a1, "sba"), (b1, "u"), (a2, "sba")])
    assert payloads == [
        {"ids": [str(a1), str(a2)], "namespace": "sba"},
        {"ids": [str(b1)], "namespace": "u"},
    ]
    components = contract["components"]
    schema = {**components["schemas"]["AlertRemovedEvent"], "components": components}
    for data in payloads:
        Draft202012Validator(schema).validate(data)
    routed = [route(json.dumps({"event": "alert.removed", "data": d})) for d in payloads]
    # A sandbox's event reaches its own room only, never the staff room all.
    assert [r[2] if r else None for r in routed] == [("ns:sba",), ("ns:u", "all")]
