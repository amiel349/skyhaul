"""Every answer and live event that this client gets, checked against the OpenAPI contract.

The transport checks each response by operation and status, and the event listener each event
by name, so a test needs no line for it: a field the API drops, renames or adds fails whatever
test asked for it. The contract is the file in contracts/openapi/, never the service's code.

- A field the contract does not name fails: its schemas allow no additional properties.
- A status the operation does not document fails. An undocumented 5xx is a fault, not a part of
  the contract, so it is left to the test; its body must still be the API's ``Error``.
- A path under the API that is no operation (a 404, a 405) must answer with that ``Error`` too.
- What the browser itself requests in a UI test does not pass here, so it is not checked.
- Any other path (the web origin's pages, the simulator's control API) is not checked.

A message says where and what (``items.0: no raised_at``) and never quotes a value: an answer
can hold a token.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from datetime import datetime
from functools import cache
from http import HTTPStatus
from pathlib import Path
from typing import Any, Final, NamedTuple

from jsonschema import Draft202012Validator, FormatChecker, ValidationError  # type: ignore[import-untyped]
from jsonschema.exceptions import best_match  # type: ignore[import-untyped]
from referencing import Registry
from referencing.jsonschema import DRAFT202012

SPECS: Final = Path(__file__).resolve().parents[2] / "contracts" / "openapi"
FLEET: Final = "fleet-api.v1.json"
COPILOT: Final = "copilot-api.v1.json"
JSON: Final = "application/json"
METHODS: Final = frozenset({"get", "post", "put", "patch", "delete"})
ERROR: Final = "/components/schemas/Error"

_RFC_3339: Final = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")
"""How it starts. ``fromisoformat`` alone also takes ``str(datetime)`` and week dates."""
_FORMATS: Final = FormatChecker(formats=("uuid", "email"))


def _is_date_time(value: object) -> bool:
    """RFC 3339: a ``T`` and a UTC offset. jsonschema checks it only with an extra package."""
    if not isinstance(value, str):
        return True
    return bool(_RFC_3339.match(value)) and datetime.fromisoformat(value).tzinfo is not None


_FORMATS.checks("date-time", raises=ValueError)(_is_date_time)


class ContractError(AssertionError):
    """The system sent what its contract does not allow. Like a ``ServerError``, never retried:
    a rerun could hide it."""


class _Operation(NamedTuple):
    method: str
    path: re.Pattern[str]
    spec: str
    responses: Mapping[str, str]
    """Where in the spec each documented status is described (a JSON pointer)."""


class ApiContract:
    def __init__(self, specs: Mapping[str, Mapping[str, Any]]) -> None:
        """``specs``: the OpenAPI documents by name; ``FLEET`` has the live events."""
        self._specs = specs
        self._registry: Registry[Any] = Registry().with_resources(
            (f"urn:{name}", DRAFT202012.create_resource(spec)) for name, spec in specs.items()
        )
        self._base = f"{specs[FLEET]['servers'][0]['url']}/"
        self._operations = [op for name, spec in specs.items() for op in _operations(name, spec)]
        self._validators: dict[str, Draft202012Validator] = {}

    def check_response(
        self, method: str, target: str, status: int, content_type: str, content: bytes
    ) -> None:
        """``target`` is the request path, with or without a query. Raises ``ContractError``."""
        path = target.partition("?")[0]
        if problem := self._response_problem(method, path, status, content_type, content):
            raise ContractError(f"{method} {path} -> {status}: {problem}")

    def check_event(self, name: str, data: object) -> None:
        """A Socket.IO event the server pushed. Raises ``ContractError``."""
        if name not in self._specs[FLEET]["x-socketio"]["server_events"]:
            raise ContractError(f"event {name}: the contract has no such event")
        if problem := self._problem(FLEET, f"/x-socketio/server_events/{name}", data):
            raise ContractError(f"event {name}: {problem}")

    def _response_problem(
        self, method: str, path: str, status: int, content_type: str, content: bytes
    ) -> str:
        operation = next(
            (op for op in self._operations if op.method == method and op.path.fullmatch(path)), None
        )
        if operation is None and method == "OPTIONS":
            return ""  # a browser's CORS preflight that Flask answers itself, not an operation
        if operation is None:
            if not path.startswith(self._base):
                return ""
            if status < HTTPStatus.BAD_REQUEST:
                return "the contract has no such operation"
            return self._body_problem(FLEET, ERROR, content_type, content)
        described = operation.responses.get(str(status))
        if described is None:
            if status < HTTPStatus.INTERNAL_SERVER_ERROR:
                return "the operation does not document this status"
            return self._body_problem(operation.spec, ERROR, content_type, content)
        if "content" not in self._at(operation.spec, described):
            return "a body where the contract has none" if content else ""
        schema = f"{described}/content/{_escaped(JSON)}/schema"
        return self._body_problem(operation.spec, schema, content_type, content)

    def _body_problem(self, spec: str, schema: str, content_type: str, content: bytes) -> str:
        media_type = content_type.partition(";")[0].strip().lower()
        if media_type != JSON:
            return f"the body is {media_type or 'of no type'}, not {JSON}"
        try:
            body = json.loads(content)
        except ValueError:
            return "the body is not JSON"
        return self._problem(spec, schema, body)

    def _problem(self, spec: str, schema: str, body: object) -> str:
        """What is wrong with ``body``, empty when nothing is."""
        reference = f"urn:{spec}#{schema}"
        validator = self._validators.get(reference)
        if validator is None:
            validator = self._validators[reference] = Draft202012Validator(
                {"$ref": reference}, registry=self._registry, format_checker=_FORMATS
            )
        problems = {_described(error) for error in validator.iter_errors(body)}
        return "; ".join(sorted(problems))

    def _at(self, spec: str, pointer: str) -> Any:
        return self._registry.resolver().lookup(f"urn:{spec}#{pointer}").contents


@cache
def api_contract() -> ApiContract:
    """The contract as committed, read once."""
    return ApiContract({name: json.loads((SPECS / name).read_bytes()) for name in (FLEET, COPILOT)})


def _operations(name: str, spec: Mapping[str, Any]) -> Iterator[_Operation]:
    base = spec["servers"][0]["url"]
    # Fewest parameters first: a fixed path wins over one with a parameter.
    for path, item in sorted(spec["paths"].items(), key=lambda entry: entry[0].count("{")):
        pattern = re.sub(r"\\\{\w+\\\}", "[^/]+", re.escape(base + path))
        for method in METHODS & item.keys():
            here = f"/paths/{_escaped(path)}/{method}/responses"
            yield _Operation(
                method.upper(),
                re.compile(pattern),
                name,
                {
                    status: response.get("$ref", f"#{here}/{status}")[1:]
                    for status, response in item[method]["responses"].items()
                },
            )


def _escaped(token: str) -> str:
    """One step of a JSON pointer."""
    return token.replace("~", "~0").replace("/", "~1")


def _described(error: ValidationError) -> str:
    """Where, and which rule or field: names only, never a value."""
    # Under a oneOf or anyOf, the closest branch says more than "matches none".
    error = best_match([error]) or error
    where = ".".join(str(step) for step in error.absolute_path) or "the body"
    names: set[str] = set()
    if error.validator == "required":
        names = set(error.validator_value) - error.instance.keys()
        return f"{where}: no {', '.join(sorted(names))}"
    if error.validator == "additionalProperties":
        names = error.instance.keys() - error.schema.get("properties", {}).keys()
        return f"{where}: {', '.join(sorted(names))} not in the contract"
    if error.validator == "type":
        return f"{where}: {type(error.instance).__name__}, not {error.validator_value}"
    return f"{where}: breaks {error.validator}"
