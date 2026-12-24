"""A fault has the contract's error shape and the request id, and the access log names the
request id (#24). The other errors are proved over HTTP in ``tests/api/edge/test_errors.py``."""

from __future__ import annotations

import json
import logging
import uuid
from http import HTTPStatus

import pytest
from flask import Flask
from flask.testing import FlaskClient
from jsonschema import Draft202012Validator
from skyhaul_api.logs import JsonFormatter
from skyhaul_api.openapi import API_PREFIX

SENSITIVE_HEADER = "Bearer header-value-that-must-not-leak"


def _access_line(caplog: pytest.LogCaptureFixture) -> dict[str, object]:
    records = [r for r in caplog.records if r.name == "skyhaul_api.access"]
    line: dict[str, object] = json.loads(JsonFormatter().format(records[-1]))
    return line


def test_a_fault_has_the_contract_shape_and_the_request_id_and_is_logged_without_secrets(
    client: FlaskClient,
    error_validator: Draft202012Validator,
    caplog: pytest.LogCaptureFixture,
    fault_secret: str,
) -> None:
    """A route that fails (only the test app has one): the other errors' answers are proved
    over HTTP in ``tests/api/edge/test_errors.py``; this is the 500 and the access log."""
    caplog.set_level(logging.INFO)
    request_id = str(uuid.uuid4())
    headers = {"X-Request-ID": request_id, "Authorization": SENSITIVE_HEADER}

    response = client.get(f"{API_PREFIX}/_test/fault", headers=headers)

    body = response.get_json()
    assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
    error_validator.validate(body)
    assert body["error"] == "internal_error"
    assert body["request_id"] == request_id == response.headers["X-Request-ID"]
    raw = response.get_data(as_text=True)
    for leak in (SENSITIVE_HEADER, "header-value", fault_secret, "Traceback"):
        assert leak not in raw
    line = _access_line(caplog)
    assert (line["request_id"], line["status"]) == (request_id, HTTPStatus.INTERNAL_SERVER_ERROR)
    assert "header-value" not in json.dumps(line)


def test_the_access_line_has_the_request_id_the_api_made_in_place_of_an_invalid_one(
    client: FlaskClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)

    response = client.get(f"{API_PREFIX}/nowhere", headers={"X-Request-ID": "not-a-uuid"})

    line = _access_line(caplog)
    assert line["request_id"] == response.headers["X-Request-ID"] != "not-a-uuid"
    assert line["status"] == HTTPStatus.NOT_FOUND


def test_a_log_records_own_correlation_id_is_kept_during_a_request(app: Flask) -> None:
    import logging

    from skyhaul_api.logs import RequestIdFilter

    record = logging.LogRecord("t", logging.INFO, __file__, 1, "command sent", None, None)
    record.correlation_id = "command-correlation"
    plain = logging.LogRecord("t", logging.INFO, __file__, 1, "request log", None, None)

    with app.test_request_context(headers={"X-Request-ID": "6f1f2a62-3a5c-4c7e-9a1b-2b3c4d5e6f70"}):
        RequestIdFilter().filter(record)
        RequestIdFilter().filter(plain)

    assert record.correlation_id == "command-correlation"
    assert record.request_id == "6f1f2a62-3a5c-4c7e-9a1b-2b3c4d5e6f70"
    assert plain.correlation_id == plain.request_id == "6f1f2a62-3a5c-4c7e-9a1b-2b3c4d5e6f70"
