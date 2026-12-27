import json
from datetime import datetime, timedelta, timezone

import pytest

from agent.api_client import ApiClient
from agent.identity import Identity
from agent.runner import Agent, AgentStopped

ID_1 = "5d3508b7-335c-4bcb-b533-b7aed8ddba85"
ID_2 = "af4a9b03-49ee-46bd-9b17-80497850b7e9"
GUID = "55f66d60-9afe-42cb-bc05-4e52e359dd30"
START = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
HEALTH = {"cpuPercent": 12.5, "memoryPercent": 48.0, "diskPercent": 61.2, "uptimeSeconds": 86400}


class EndOfTest(Exception):
    """Raised by the fake wait to leave run_forever."""


class World:
    """The agent under test, with a fake clock that only moves when the agent waits."""

    def __init__(self, server, api_key):
        self.time = START
        self.waits = []
        self.max_waits = 10_000
        self.jitter = 1.0
        self.ip = "192.168.56.101"
        self.agent = Agent(
            client=ApiClient(server.url, api_key, timeout=(1, 0.1)),
            identity=Identity(GUID, "pc1.corp.example.test", "Windows 11 Pro 10.0.22631"),
            collect_health=lambda: dict(HEALTH),
            get_ip_address=lambda: self.ip,
            now=lambda: self.time,
            wait=self.wait,
            jitter=lambda: self.jitter,
            interval_seconds=60,
        )

    def wait(self, seconds):
        self.waits.append(seconds)
        self.time += timedelta(seconds=seconds)
        if len(self.waits) >= self.max_waits:
            raise EndOfTest

    def run(self, waits):
        self.max_waits = waits
        with pytest.raises(EndOfTest):
            self.agent.run_forever()


@pytest.fixture
def world(server, api_key):
    return World(server, api_key)


def checkin(registration_id=ID_1, collected_at="2026-12-26T12:00:00.000Z"):
    return {
        "registrationId": registration_id, "machineGuid": GUID, "collectedAt": collected_at,
        "agentVersion": "3.0.0", "ipAddress": "192.168.56.101", "health": HEALTH,
    }


# --- normal operation ---

@pytest.mark.parametrize("status", [200, 201])
def test_exact_bodies_and_fresh_samples(server, world, status):
    server.enrolled(ID_1, status)
    server.answer(204)
    server.answer(204)
    world.run(waits=2)
    assert [request.body for request in server.requests] == [
        {
            "dnsHostName": "pc1.corp.example.test", "machineGuid": GUID,
            "osVersion": "Windows 11 Pro 10.0.22631", "agentVersion": "3.0.0",
        },
        checkin(),
        checkin(collected_at="2026-12-26T12:01:00.000Z"),
    ]
    assert world.waits == [60, 60]


def test_unknown_ip_address_is_omitted(server, world):
    world.ip = None
    server.enrolled(ID_1)
    server.answer(204)
    world.agent.run_once()
    expected = checkin()
    del expected["ipAddress"]
    assert server.requests[1].body == expected


# --- enrollment ---

@pytest.mark.parametrize("failure", ["drop", "hang", 500, 503, "CONCURRENT_UPDATE"])
def test_enroll_retries_temporary_problems(server, world, failure):
    for _ in range(2):
        if failure == "CONCURRENT_UPDATE":
            server.problem(409, failure)
        else:
            server.answer(failure, b"not json")
    server.enrolled(ID_1)
    world.agent.enroll()
    assert world.waits == [1, 2]
    assert server.paths == ["enroll"] * 3


def test_backoff_is_exponential_and_capped(server, world):
    for _ in range(9):
        server.answer(503)
    server.enrolled(ID_1)
    world.agent.enroll()
    assert world.waits == [1, 2, 4, 8, 16, 32, 60, 60, 60]


def test_backoff_jitter(server, world):
    world.jitter = 0.0
    server.answer(503)
    server.answer(503)
    server.enrolled(ID_1)
    world.agent.enroll()
    assert world.waits == [0.5, 1.0]


@pytest.mark.parametrize("status, code, message", [
    (400, "UNKNOWN_FIELD", "UNKNOWN_FIELD"),
    (400, "MALFORMED_JSON", "MALFORMED_JSON"),
    (401, "UNAUTHORIZED", "EAM_AGENT_API_KEY"),
    (422, "VALIDATION_FAILED", "dnsHostName: is bad"),
    (409, "IDENTITY_MISMATCH", "An admin must resolve it"),
    (409, "ENROLLMENT_CONFLICT", "An admin must resolve it"),
    (409, "SOMETHING_NEW", "SOMETHING_NEW"),
    (404, "", "HTTP 404"),
    (302, "", "HTTP 302"),
])
def test_enroll_stops(server, world, status, code, message):
    server.problem(status, code, errors=[{"field": "dnsHostName", "message": "is bad"}])
    with pytest.raises(AgentStopped, match=message):
        world.agent.run_forever()
    assert server.paths == ["enroll"] and world.waits == []


@pytest.mark.parametrize("body", [
    b"", b"<html>", {}, {"registrationId": None}, {"registrationId": 7}, {"registrationId": "abc"},
    {"registrationId": "{" + ID_1 + "}"},
])
def test_enroll_success_without_a_valid_id_stops(server, world, body):
    server.answer(200, body)
    with pytest.raises(AgentStopped, match="no valid registrationId"):
        world.agent.enroll()


# --- check-ins ---

def test_unknown_endpoint_enrolls_again_and_resends_once(server, world):
    server.enrolled(ID_1)
    server.problem(404, "ENDPOINT_NOT_FOUND")
    server.enrolled(ID_2)
    server.answer(204)
    server.answer(204)
    world.run(waits=2)
    assert server.paths == ["enroll", "checkins", "enroll", "checkins", "checkins"]
    assert server.requests[3].body == checkin(ID_2)
    assert server.requests[4].body["registrationId"] == ID_2


def test_second_not_found_waits_for_the_next_interval(server, world, caplog):
    server.enrolled(ID_1)
    server.problem(404, "ENDPOINT_NOT_FOUND")
    server.enrolled(ID_2)
    server.problem(404, "ENDPOINT_NOT_FOUND")
    world.run(waits=1)
    assert server.paths == ["enroll", "checkins", "enroll", "checkins"]
    assert world.waits == [60]
    assert "Check-in failed: HTTP 404" in caplog.text


@pytest.mark.parametrize("status, code", [
    (401, "UNAUTHORIZED"), (409, "IDENTITY_MISMATCH"), (409, "ENROLLMENT_CONFLICT"),
    (400, "UNKNOWN_FIELD"), (422, "VALIDATION_FAILED"), (200, ""),
])
def test_enrolling_again_can_also_stop_the_agent(server, world, status, code):
    server.enrolled(ID_1)
    server.problem(404, "ENDPOINT_NOT_FOUND")
    server.problem(status, code)
    with pytest.raises(AgentStopped):
        world.agent.run_forever()
    assert server.paths == ["enroll", "checkins", "enroll"]


def test_enrolling_again_also_retries(server, world):
    server.enrolled(ID_1)
    server.problem(404, "ENDPOINT_NOT_FOUND")
    server.answer(503)
    server.enrolled(ID_2)
    server.answer(204)
    world.run(waits=2)
    assert world.waits == [1, 60]


@pytest.mark.parametrize("status, code, message", [
    (401, "UNAUTHORIZED", "EAM_AGENT_API_KEY"),
    (409, "IDENTITY_MISMATCH", "An admin must resolve it"),
    (400, "UNKNOWN_FIELD", "UNKNOWN_FIELD"),
])
def test_check_in_stops(server, world, status, code, message):
    server.enrolled(ID_1)
    server.problem(status, code)
    with pytest.raises(AgentStopped, match=message):
        world.agent.run_forever()
    assert world.waits == []


def test_validation_error_is_explained_and_the_agent_continues(server, world, caplog):
    server.enrolled(ID_1)
    server.problem(422, "VALIDATION_FAILED", errors=[{"field": "collectedAt", "message": "must be recent"}])
    server.answer(204)
    world.run(waits=2)
    assert "collectedAt: must be recent" in caplog.text and "clock" in caplog.text
    assert server.requests[2].body["collectedAt"] == "2026-12-26T12:01:00.000Z"


@pytest.mark.parametrize("failure", ["drop", "hang", 500, 503, 200, 302, 404, "CONCURRENT_UPDATE"])
def test_failed_check_in_is_dropped_and_the_next_one_is_fresh(server, world, caplog, failure):
    server.enrolled(ID_1)
    if failure == "CONCURRENT_UPDATE":
        server.problem(409, failure)
    else:
        server.answer(failure, b"not json")
    server.answer(204)
    world.run(waits=2)
    assert "Check-in failed" in caplog.text
    assert server.paths == ["enroll", "checkins", "checkins"]
    assert server.requests[2].body == checkin(collected_at="2026-12-26T12:01:00.000Z")
    assert world.waits == [60, 60]


# --- --once ---

def test_once_gives_up_after_three_enroll_attempts(server, world):
    for _ in range(3):
        server.answer(503)
    with pytest.raises(AgentStopped, match="after 3 attempts"):
        world.agent.run_once()
    assert server.paths == ["enroll"] * 3 and world.waits == [1, 2]


@pytest.mark.parametrize("status", [200, 422, 500])
def test_once_fails_when_the_check_in_fails(server, world, status):
    server.enrolled(ID_1)
    server.answer(status)
    with pytest.raises(AgentStopped, match="check-in failed"):
        world.agent.run_once()
    assert server.paths == ["enroll", "checkins"] and world.waits == []


def test_once_enrolls_again_when_needed(server, world):
    server.enrolled(ID_1)
    server.problem(404, "ENDPOINT_NOT_FOUND")
    server.enrolled(ID_2)
    server.answer(204)
    world.agent.run_once()
    assert server.paths == ["enroll", "checkins", "enroll", "checkins"]


def test_key_echoed_by_the_server_is_not_logged(server, world, api_key, caplog):
    server.enrolled(ID_1)
    server.problem(422, "VALIDATION_FAILED", errors=[{"field": "x", "message": api_key}])
    server.answer(500, {"code": api_key, "detail": json.dumps({"X-API-Key": api_key})})
    world.run(waits=2)
    assert "[key]" in caplog.text and api_key not in caplog.text
