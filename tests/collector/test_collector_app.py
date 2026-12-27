import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from collector.store import Store
from tests.collector.conftest import (
    KEY_B, MACHINE, REGISTRATION, WRONG_KEY, checkin_body, enroll_body, incident_body,
)

BODIES = {"enroll": enroll_body, "checkins": checkin_body, "incidents": incident_body}
TABLES = {"checkins": "telemetry", "incidents": "incidents"}
routes = pytest.mark.parametrize("route", BODIES)


def assert_problem(response, status, code):
    assert (response.status_code, response.json()["code"]) == (status, code)
    assert response.headers["Content-Type"] == "application/problem+json"
    assert response.json()["status"] == status
    assert "Traceback" not in response.text


def assert_untouched(collector, java):
    assert java.requests == []
    assert collector.rows("endpoints") == collector.rows("telemetry") == collector.rows("incidents") == []


# --- success ---

def test_enroll(collector, java):
    response = collector.post("enroll", enroll_body())
    assert (response.status_code, response.json()["registrationId"]) == (201, REGISTRATION)
    [endpoint] = collector.rows("endpoints")
    assert (endpoint["host_name"], endpoint["registration_id"]) == ("lab-pc01.corp.example.test", REGISTRATION)


def test_check_in(collector):
    response = collector.post("checkins", checkin_body())
    assert (response.status_code, response.content) == (204, b"")
    [row] = collector.rows("telemetry")
    assert (row["cpu_percent"], row["uptime_seconds"], row["ip_address"]) == (12.5, 86400, "192.168.56.101")
    assert row["received_at"] == "2026-12-27T12:00:00.000000Z"
    assert (row["relay_result"], row["relay_status"], row["relay_code"]) == ("ACCEPTED", 204, None)


@pytest.mark.parametrize("status", [200, 201])
def test_incident(collector, java, status):
    java.answer = (status, {"id": 7}, {})
    response = collector.post("incidents", incident_body())
    assert (response.status_code, response.json()) == (status, {"id": 7})
    [row] = collector.rows("incidents")
    assert (row["dedup_key"], row["relay_result"], row["relay_status"]) == ("port:4444", "ACCEPTED", status)


@routes
def test_java_gets_the_original_bytes_and_key_b(collector, java, route):
    raw = json.dumps({**BODIES[route](), "unknown": [1.50, "é"]}, indent=3, ensure_ascii=False).encode()
    collector.post(route, raw)
    [request] = java.requests
    assert request.raw == raw
    assert request.path == f"/api/agent/{route}"
    sent = {name.lower(): value for name, value in request.headers.items()}
    assert sent["x-api-key"] == KEY_B


@routes
def test_stored_before_relayed(collector, java, route):
    seen = []
    java.on_request = lambda request: seen.append(collector.rows(TABLES.get(route, "endpoints")))
    collector.post(route, BODIES[route]())
    [[row]] = seen
    assert row["machine_guid"] == MACHINE
    assert row.get("relay_result", "PENDING") == "PENDING"


def test_resent_sample_makes_one_row(collector, java):
    java.answer = (500, {}, {})
    collector.post("checkins", checkin_body())
    java.answer = None
    assert collector.post("checkins", checkin_body()).status_code == 204
    [row] = collector.rows("telemetry")
    assert row["relay_result"] == "ACCEPTED"
    assert len(java.requests) == 2


def test_parallel_check_ins_are_all_stored(collector, java):
    def send(second):
        return collector.post("checkins", checkin_body(collectedAt=f"2026-12-27T11:00:{second:02}Z")).status_code

    with ThreadPoolExecutor(20) as pool:
        assert list(pool.map(send, range(20))) == [204] * 20
    rows = collector.rows("telemetry")
    assert [row["relay_result"] for row in rows] == ["ACCEPTED"] * 20
    assert len(java.requests) == 20


# --- authentication ---

@routes
@pytest.mark.parametrize("key", [None, WRONG_KEY, KEY_B])
def test_wrong_or_missing_key(collector, java, route, key):
    assert_problem(collector.post(route, BODIES[route](), key=key), 401, "UNAUTHORIZED")
    assert_untouched(collector, java)


def test_without_a_key_hash_everything_is_401(make_collector, java):
    collector = make_collector(agent_key_digest=None)
    assert_problem(collector.post("enroll", enroll_body()), 401, "UNAUTHORIZED")
    assert_untouched(collector, java)


def test_key_is_checked_before_everything_else(collector):
    for options in ({"body": b"{"}, {"body": b"x" * 20000}, {"path": "/other"}, {"method": "GET"}):
        assert collector.post("enroll", key=WRONG_KEY, **options).status_code == 401


# --- invalid requests ---

@routes
@pytest.mark.parametrize("raw", [
    b"", b"[]", b'{"a":1,"a":1}', b'{"a":NaN}', b"[" * 16000, b'{"a":' + b"9" * 16000 + b"}", b'{"a":1e999}',
])
def test_malformed_json(collector, java, route, raw):
    assert_problem(collector.post(route, raw), 400, "MALFORMED_JSON")
    assert_untouched(collector, java)


@routes
def test_validation_failure(collector, java, route):
    response = collector.post(route, {**BODIES[route](), "machineGuid": "x"})
    assert_problem(response, 422, "VALIDATION_FAILED")
    assert response.json()["errors"] == [{"field": "machineGuid", "message": "must be a valid UUID"}]
    assert_untouched(collector, java)


def test_body_limit(collector, java):
    raw = json.dumps(checkin_body()).encode()
    assert collector.post("checkins", raw.ljust(16 * 1024)).status_code == 204
    for data in (raw.ljust(16 * 1024 + 1), b" " * 50_000):
        assert_problem(collector.post("checkins", data), 413, "PAYLOAD_TOO_LARGE")
    assert len(java.requests) == 1


def test_chunked_body(collector, java):
    raw = json.dumps(checkin_body()).encode()
    assert collector.post("checkins", data=iter([raw[:50], raw[50:]])).status_code == 204
    assert java.requests[0].raw == raw
    # Valid JSON up to the limit, so cutting it off there would look like a good request.
    too_long = iter([raw.ljust(16 * 1024), b"more"])
    assert_problem(collector.post("checkins", data=too_long), 413, "PAYLOAD_TOO_LARGE")
    assert len(java.requests) == 1


@pytest.mark.parametrize("path", [
    "/", "/api/endpoints", "/api/agent", "/api/agent/enroll/", "/api/agent//enroll", "/static/x",
    "/api/agent/enroll/../../endpoints", "/api/agent/other",
])
def test_unknown_paths(collector, java, path):
    assert_problem(collector.post("", b"{}", path=path), 404, "NOT_FOUND")
    assert_untouched(collector, java)


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE", "OPTIONS", "PATCH"])
def test_other_methods(collector, java, method):
    assert_problem(collector.post("enroll", method=method), 405, "METHOD_NOT_ALLOWED")
    assert_untouched(collector, java)


def test_unexpected_error_is_a_plain_500(collector, monkeypatch, caplog):
    def fail(*args):
        raise RuntimeError("internal detail")
    monkeypatch.setattr("collector.relay.Relay.send", fail)
    response = collector.post("enroll", enroll_body())
    assert_problem(response, 500, "INTERNAL_ERROR")
    assert "internal detail" not in response.text
    assert "Unexpected error" in caplog.text


# --- answers from Java ---

@pytest.mark.parametrize("route, status, code", [
    ("checkins", 400, "UNKNOWN_FIELD"), ("checkins", 400, "MALFORMED_JSON"),
    ("checkins", 404, "ENDPOINT_NOT_FOUND"), ("checkins", 409, "IDENTITY_MISMATCH"),
    ("checkins", 422, "VALIDATION_FAILED"), ("incidents", 409, "EVENT_ID_CONFLICT"),
    ("incidents", 409, "CONCURRENT_UPDATE"),
])
def test_contract_errors_are_passed_on(collector, java, route, status, code):
    java.problem(status, code)
    response = collector.post(route, BODIES[route]())
    assert_problem(response, status, code)
    assert response.json()["detail"] == "from Java"
    [row] = collector.rows(TABLES[route])
    assert (row["relay_result"], row["relay_status"], row["relay_code"]) == ("REJECTED", status, code)


def test_rejected_enrollment_keeps_the_known_identity(collector, java):
    collector.post("enroll", enroll_body())
    java.problem(409, "ENROLLMENT_CONFLICT")
    response = collector.post("enroll", enroll_body(dnsHostName="other"))
    assert_problem(response, 409, "ENROLLMENT_CONFLICT")
    [endpoint] = collector.rows("endpoints")
    assert (endpoint["host_name"], endpoint["registration_id"]) == ("lab-pc01.corp.example.test", REGISTRATION)


@routes
@pytest.mark.parametrize("answer", [
    ("drop", None, {}), (500, {"code": "VALIDATION_FAILED"}, {}), (503, b"", {}),
    (302, {}, {"Location": "/elsewhere"}), (307, {}, {"Location": "/elsewhere"}),
    (404, {"status": 404}, {}), (404, b"<html>", {}), (404, {"code": "VALIDATION_FAILED"}, {}),
    (404, {"code": ["ENDPOINT_NOT_FOUND"]}, {}),
    (400, {}, {}), (409, {"code": "OTHER"}, {}), (422, [], {}), (403, {"code": "UNAUTHORIZED"}, {}),
    (200, b"<html>", {}), (201, [], {}), (202, {"registrationId": REGISTRATION}, {}),
    (200, b"[" * 60000, {}), (200, b" " * 70000 + b"{}", {}),
], ids=lambda answer: str(answer[0]))
def test_unusable_answers_become_503(collector, java, route, answer):
    java.answer = answer
    assert_problem(collector.post(route, BODIES[route]()), 503, "UPSTREAM_UNAVAILABLE")
    assert len(java.requests) == 1  # no redirect followed
    status = None if answer[0] == "drop" else answer[0]
    if route in TABLES:
        [row] = collector.rows(TABLES[route])
        assert (row["relay_result"], row["relay_status"]) == ("UNAVAILABLE", status)


@pytest.mark.parametrize("body", [
    {}, {"registrationId": None}, {"registrationId": 5}, {"registrationId": "x"},
    {"registrationId": REGISTRATION + "\n"},
])
@pytest.mark.parametrize("status", [200, 201])
def test_enrollment_without_a_registration_id(collector, java, status, body):
    java.answer = (status, body, {})
    assert_problem(collector.post("enroll", enroll_body()), 503, "UPSTREAM_UNAVAILABLE")
    assert collector.rows("endpoints")[0]["registration_id"] is None


def test_204_for_an_enrollment_is_unusable(collector, java):
    java.answer = (204, None, {})
    assert_problem(collector.post("enroll", enroll_body()), 503, "UPSTREAM_UNAVAILABLE")


@routes
def test_401_from_java_never_reaches_the_agent(collector, java, route, caplog):
    java.problem(401, "UNAUTHORIZED")
    response = collector.post(route, BODIES[route]())
    assert_problem(response, 503, "UPSTREAM_UNAVAILABLE")
    assert "UNAUTHORIZED" not in response.text
    assert "EAM_COLLECTOR_JAVA_API_KEY" in caplog.text
    if route in TABLES:
        assert collector.rows(TABLES[route])[0]["relay_status"] == 401


def test_java_is_down(make_collector, java):
    collector = make_collector(java_url="http://127.0.0.1:1")
    assert_problem(collector.post("checkins", checkin_body()), 503, "UPSTREAM_UNAVAILABLE")
    assert collector.rows("telemetry")[0]["relay_result"] == "UNAVAILABLE"


@pytest.mark.parametrize("answer", [("hang", None, {}), (200, b" " * 60000, {"X-Drip": "1"})])
def test_slow_java(collector, java, monkeypatch, answer):
    monkeypatch.setattr("collector.relay.TOTAL_TIMEOUT_SECONDS", 0.3)  # also limits a dripping answer
    java.answer = answer
    assert_problem(collector.post("checkins", checkin_body()), 503, "UPSTREAM_UNAVAILABLE")
    assert collector.rows("telemetry")[0]["relay_result"] == "UNAVAILABLE"


def test_read_timeout(collector, java, monkeypatch, caplog):
    monkeypatch.setattr("collector.relay.READ_TIMEOUT_SECONDS", 0.2)
    java.answer = ("hang", None, {})
    assert_problem(collector.post("checkins", checkin_body()), 503, "UPSTREAM_UNAVAILABLE")
    assert "ReadTimeout" in caplog.text


def test_timeouts_stay_below_the_agents():
    from agent.api_client import READ_TIMEOUT_SECONDS
    from collector.relay import TOTAL_TIMEOUT_SECONDS
    from collector.store import BUSY_TIMEOUT_SECONDS
    assert TOTAL_TIMEOUT_SECONDS + 2 * BUSY_TIMEOUT_SECONDS <= READ_TIMEOUT_SECONDS - 3


def test_proxy_variables_are_ignored(collector, java, monkeypatch):
    for name in ("HTTP_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    assert collector.post("checkins", checkin_body()).status_code == 204


# --- store failures ---

def broken(*args):
    raise OSError("disk full")


@routes
def test_store_failure_still_relays(collector, java, monkeypatch, caplog, route):
    monkeypatch.setattr(Store, "_transaction", broken)
    assert collector.post(route, BODIES[route]()).status_code in (201, 204)
    assert len(java.requests) == 1
    assert "disk full" in caplog.text


def test_failure_to_record_the_result_keeps_javas_answer(collector, java, monkeypatch, caplog):
    monkeypatch.setattr(Store, "_record", staticmethod(broken))
    java.problem(404, "ENDPOINT_NOT_FOUND")
    assert_problem(collector.post("checkins", checkin_body()), 404, "ENDPOINT_NOT_FOUND")
    java.answer = None
    assert collector.post("incidents", incident_body()).status_code == 201
    assert collector.rows("telemetry")[0]["relay_result"] == "PENDING"
    assert "record_checkin failed" in caplog.text and "record_incident failed" in caplog.text
