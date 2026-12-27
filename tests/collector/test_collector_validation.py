import json

import pytest

from collector.validation import (
    MalformedJson, ValidationFailed, parse_object, validate_checkin, validate_enroll, validate_incident,
)
from tests.collector.conftest import checkin_body, enroll_body, incident_body


@pytest.mark.parametrize("raw", [
    b"", b"{", b"[]", b"null", b'"text"', b"{} {}", b"\xff", b"\xef\xbb\xbf{}", '{"a":1}'.encode("utf-16"),
    b'{"a":1,"a":2}', b'{"a":{"b":1,"\\u0062":2}}',  # duplicates, also when escaped
    b'{"a":NaN}', b'{"a":Infinity}', b'{"a":-Infinity}',
    b'{"a":1e999}', b'{"a":-1e999}', b'{"a":' + b"9" * 400 + b"}", b'{"a":' + b"9" * 16000 + b"}",
    b'{"a":0.' + b"1" * 2000 + b"}",
    b'{"a":' + b"[" * 200 + b"]" * 200 + b"}", b"[" * 16000, b'{"a":' * 3000,
    b'{"a":' * 2500 + b"1" + b"}" * 2500,
    b'{"a":"\\ud800"}', b'{"\\ud800":1}',
])
def test_malformed_json(raw):
    with pytest.raises(MalformedJson):
        parse_object(raw)


def test_valid_json():
    assert parse_object('{"a":[1,2.5,"é\\ud83d\\ude00",null,true]}'.encode()) == {"a": [1, 2.5, "é😀", None, True]}


def failing_fields(validate, body, clock):
    with pytest.raises(ValidationFailed) as error:
        validate(body, clock())
    return [item["field"] for item in error.value.errors]


def test_values_are_normalized(clock):
    values = validate_checkin(checkin_body(machineGuid=checkin_body()["machineGuid"].upper()), clock())
    assert values["machine_guid"] == checkin_body()["machineGuid"]
    assert values["collected_at"] == "2026-12-27T11:59:58.123000Z"
    assert json.loads(validate_incident(incident_body(), clock())["evidence"]) == incident_body()["evidence"]


def test_all_errors_are_listed(clock):
    assert failing_fields(validate_checkin, {"health": {}}, clock) == [
        "registrationId", "machineGuid", "collectedAt", "agentVersion",
        "health.cpuPercent", "health.memoryPercent", "health.diskPercent", "health.uptimeSeconds",
    ]
    assert len(failing_fields(validate_incident, {}, clock)) == 9
    assert failing_fields(validate_enroll, {}, clock) == ["dnsHostName", "machineGuid"]


@pytest.mark.parametrize("health", [
    {"cpuPercent": -0.1}, {"cpuPercent": 100.1}, {"memoryPercent": "50"}, {"diskPercent": True},
    {"uptimeSeconds": -1}, {"uptimeSeconds": 1.5}, {"uptimeSeconds": 2**63}, {"cpuPercent": 10**300},
])
def test_invalid_health(clock, health):
    body = checkin_body(health={**checkin_body()["health"], **health})
    assert failing_fields(validate_checkin, body, clock) == ["health." + next(iter(health))]


@pytest.mark.parametrize("field, value", [
    ("machineGuid", "nope"), ("machineGuid", 5), ("machineGuid", "{0f8fad5b-d9cb-469f-a165-70867728950e}"),
    ("agentVersion", " "), ("agentVersion", "x" * 51), ("agentVersion", 3), ("health", []),
    ("ipAddress", ""), ("ipAddress", "host"), ("ipAddress", "1" * 46), ("ipAddress", "1.2.3.4\n"),
    ("collectedAt", "2026-12-27T12:00:00"), ("collectedAt", "2026-12-27T12:00:00+00:00"),
    ("collectedAt", "2026-12-27"), ("collectedAt", "2026-13-27T12:00:00Z"), ("collectedAt", 1798372800),
])
def test_invalid_checkin_fields(clock, field, value):
    assert failing_fields(validate_checkin, checkin_body(**{field: value}), clock) == [field]


@pytest.mark.parametrize("validate, body, field, first, last, before, after", [
    (validate_checkin, checkin_body, "collectedAt", "2026-12-26T12:00:00Z", "2026-12-27T12:05:00Z",
     "2026-12-26T11:59:59.999Z", "2026-12-27T12:05:00.001Z"),
    (validate_incident, incident_body, "occurredAt", "2026-12-20T12:00:00Z", "2026-12-27T12:05:00Z",
     "2026-12-20T11:59:59.999Z", "2026-12-27T12:05:00.001Z"),
])
def test_time_windows_are_inclusive(clock, validate, body, field, first, last, before, after):
    for value in (first, last):
        validate(body(**{field: value}), clock())
    for value in (before, after):
        assert failing_fields(validate, body(**{field: value}), clock) == [field]


@pytest.mark.parametrize("field, value", [
    ("eventId", "x"), ("type", "OTHER"), ("type", ["LOW"]), ("severity", "low"), ("source", "WAZUH"),
    ("dedupKey", ""), ("dedupKey", "x" * 201), ("evidence", []), ("evidence", "text"),
    ("evidence", {"a": "é" * 1021}),  # 2050 bytes
])
def test_invalid_incident_fields(clock, field, value):
    assert failing_fields(validate_incident, incident_body(**{field: value}), clock) == [field]


def test_evidence_of_exactly_2048_bytes(clock):
    validate_incident(incident_body(evidence={"a": "é" * 1020}), clock())


@pytest.mark.parametrize("field, value", [
    ("dnsHostName", " "), ("dnsHostName", "x" * 256), ("directoryGuid", "x"), ("osVersion", "x" * 256),
])
def test_invalid_enroll_fields(clock, field, value):
    assert failing_fields(validate_enroll, enroll_body(**{field: value}), clock) == [field]


def test_optional_fields_and_unknown_fields_pass(clock):
    validate_enroll({"dnsHostName": "pc", "machineGuid": enroll_body()["machineGuid"], "extra": 1}, clock())
    body = checkin_body(extra=1)
    del body["ipAddress"]
    assert validate_checkin(body, clock())["ip_address"] is None
