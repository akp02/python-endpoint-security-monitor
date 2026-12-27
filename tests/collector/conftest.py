"""Shared fixtures: a settable clock, test keys and a check that no key ever leaks."""

import hashlib
from datetime import datetime, timedelta, timezone

import pytest

KEY_A = "agent-key-A-DO-NOT-LEAK-123"
KEY_B = "java-key-B-DO-NOT-LEAK-456"
WRONG_KEY = "wrong-key-DO-NOT-LEAK-789"
KEY_A_HASH = hashlib.sha256(KEY_A.encode()).hexdigest()
MACHINE = "0f8fad5b-d9cb-469f-a165-70867728950e"
OTHER_MACHINE = "7c9e6679-7425-40de-944b-e07fc1f90ae7"
REGISTRATION = "5d3508b7-335c-4bcb-b533-b7aed8ddba85"
EVENT = "16fd2706-8baf-433b-82eb-8c7fada847da"


class Clock:
    def __init__(self):
        self.moment = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.moment

    def advance(self, **delta):
        self.moment += timedelta(**delta)


@pytest.fixture
def clock():
    return Clock()


def enroll_body(**changes):
    return {"dnsHostName": "lab-pc01.corp.example.test", "machineGuid": MACHINE,
            "osVersion": "Windows 11 Pro 10.0.22631", "agentVersion": "3.0.0", **changes}


def checkin_body(**changes):
    return {
        "registrationId": REGISTRATION, "machineGuid": MACHINE, "collectedAt": "2026-12-27T11:59:58.123Z",
        "agentVersion": "3.0.0", "ipAddress": "192.168.56.101",
        "health": {"cpuPercent": 12.5, "memoryPercent": 48, "diskPercent": 61.2, "uptimeSeconds": 86400},
        **changes,
    }


def incident_body(**changes):
    return {
        "eventId": EVENT, "registrationId": REGISTRATION, "machineGuid": MACHINE,
        "type": "LISTENING_PORT_CHANGE", "severity": "MEDIUM", "dedupKey": "port:4444",
        "occurredAt": "2026-12-27T11:00:00Z", "source": "AGENT", "evidence": {"port": 4444, "name": "é"},
        **changes,
    }


@pytest.fixture(autouse=True)
def keys_never_leak(caplog, capfd):
    """Every test also checks that no key is in any log record (all levels) or output."""
    caplog.set_level("DEBUG")
    yield
    captured = capfd.readouterr()
    text = captured.out + captured.err
    for when in ("setup", "call"):
        for record in caplog.get_records(when):
            text += record.getMessage() + str(record.exc_info or "") + str(record.exc_text or "")
    for name, key in {"A": KEY_A, "B": KEY_B, "wrong": WRONG_KEY, "hash": KEY_A_HASH}.items():
        assert key not in text, f"key {name} leaked"  # the message must not show it either
