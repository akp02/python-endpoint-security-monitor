import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace

import pytest

from collector.store import SCHEMA_VERSION, Store, StoreError
from collector.validation import validate_checkin, validate_enroll, validate_incident
from tests.collector.conftest import (
    MACHINE, OTHER_MACHINE, REGISTRATION, checkin_body, enroll_body, incident_body,
)

ACCEPTED = SimpleNamespace(outcome="ACCEPTED", java_status=204, code=None, registration_id=REGISTRATION)
REJECTED = SimpleNamespace(outcome="REJECTED", java_status=409, code="IDENTITY_MISMATCH", registration_id=None)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "data" / "collector.db"


@pytest.fixture
def store(path, clock):
    store = Store(str(path), clock)
    yield store
    store.close()


def rows(path, table):
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY 1")]


def test_database_settings(store, path):
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_reopening_keeps_the_data(store, path, clock):
    store.save_checkin(validate_checkin(checkin_body(), clock()))
    Store(str(path), clock).close()
    assert len(rows(path, "telemetry")) == 1


def test_unknown_schema_version_and_broken_file_are_refused(tmp_path, clock):
    newer = tmp_path / "newer.db"
    with closing(sqlite3.connect(newer)) as db:
        db.execute("PRAGMA user_version = 99")
    with pytest.raises(StoreError, match="schema version 99"):
        Store(str(newer), clock)
    broken = tmp_path / "broken.db"
    broken.write_bytes(b"not a database" * 100)
    with pytest.raises(StoreError):
        Store(str(broken), clock)
    with pytest.raises(StoreError):
        Store(str(tmp_path), clock)  # a directory


def test_resent_sample_updates_its_row(store, path, clock):
    values = validate_checkin(checkin_body(), clock())
    store.save_checkin(values)
    store.record_checkin(values, REJECTED)
    clock.advance(minutes=1)
    resent = checkin_body(machineGuid=MACHINE.upper(), collectedAt="2026-12-27T11:59:58.123000Z")
    resent["health"]["cpuPercent"] = 99
    store.save_checkin(validate_checkin(resent, clock()))
    [row] = rows(path, "telemetry")
    assert row["cpu_percent"] == 99
    assert row["received_at"] == "2026-12-27T12:01:00.000000Z"
    assert (row["relay_result"], row["relay_status"], row["relay_code"]) == ("PENDING", None, None)


def test_rejected_enrollment_keeps_the_known_identity(store, path, clock):
    first = validate_enroll(enroll_body(), clock())
    store.save_enroll(first)
    store.record_enroll(first, ACCEPTED)
    clock.advance(minutes=1)
    second = validate_enroll(enroll_body(dnsHostName="impostor", osVersion="Other"), clock())
    store.save_enroll(second)
    store.record_enroll(second, REJECTED)
    [row] = rows(path, "endpoints")
    assert (row["host_name"], row["os_version"]) == (first["host_name"], first["os_version"])
    assert row["registration_id"] == REGISTRATION
    assert row["first_seen_at"] == "2026-12-27T12:00:00.000000Z"
    assert row["last_seen_at"] == "2026-12-27T12:01:00.000000Z"
    store.record_enroll(second, ACCEPTED)
    assert rows(path, "endpoints")[0]["host_name"] == "impostor"


def test_checkin_before_any_enrollment(store, path, clock):
    values = validate_checkin(checkin_body(), clock())
    store.save_checkin(values)
    assert rows(path, "endpoints")[0]["registration_id"] is None
    store.record_checkin(values, ACCEPTED)
    [endpoint] = rows(path, "endpoints")
    assert (endpoint["registration_id"], endpoint["host_name"]) == (REGISTRATION, None)


def test_incident_retry_keeps_the_first_submission(store, path, clock):
    store.save_incident(validate_incident(incident_body(), clock()))
    store.save_incident(validate_incident(incident_body(severity="HIGH"), clock()))
    [row] = rows(path, "incidents")
    assert row["severity"] == "MEDIUM"
    assert row["evidence"] == '{"port":4444,"name":"é"}'


def test_event_id_of_another_endpoint_changes_nothing(store, path, clock):
    first = validate_incident(incident_body(), clock())
    store.save_incident(first)
    store.record_incident(first, ACCEPTED)
    before = rows(path, "incidents")
    other = validate_incident(incident_body(machineGuid=OTHER_MACHINE), clock())
    store.save_incident(other)
    store.record_incident(other, REJECTED)
    assert rows(path, "incidents") == before


def test_old_telemetry_is_deleted(store, path, clock):
    store.save_checkin(validate_checkin(checkin_body(), clock()))
    store.save_incident(validate_incident(incident_body(), clock()))
    clock.advance(days=30)
    store.save_checkin(validate_checkin(checkin_body(collectedAt="2027-01-26T12:00:00Z"), clock()))
    assert store.delete_old_telemetry(30) == 0  # exactly 30 days is kept
    clock.advance(seconds=1)
    assert store.delete_old_telemetry(30) == 1
    assert [row["collected_at"] for row in rows(path, "telemetry")] == ["2027-01-26T12:00:00.000000Z"]
    assert len(rows(path, "incidents")) == len(rows(path, "endpoints")) == 1


def test_parallel_writes(store, path, clock):
    def save(second):
        values = validate_checkin(checkin_body(collectedAt=f"2026-12-27T11:00:{second:02}Z"), clock())
        store.save_checkin(values)
        store.record_checkin(values, ACCEPTED)

    with ThreadPoolExecutor(20) as pool:
        list(pool.map(save, range(40)))
    assert [row["relay_result"] for row in rows(path, "telemetry")] == ["ACCEPTED"] * 40


def test_locked_database_gives_up_and_rolls_back(store, path, clock, monkeypatch):
    monkeypatch.setattr("collector.store.BUSY_TIMEOUT_SECONDS", 0.05)
    values = validate_checkin(checkin_body(), clock())
    with closing(sqlite3.connect(path, isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            store.save_checkin(values)
    assert rows(path, "telemetry") == rows(path, "endpoints") == []
