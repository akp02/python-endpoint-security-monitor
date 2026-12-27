"""Telemetry history in SQLite.

Every operation uses its own connection and one short transaction, so requests in different
threads never share a connection. All times are UTC text from validation.utc_text.
"""

import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import timedelta

from collector.validation import utc_text

SCHEMA_VERSION = 1
BUSY_TIMEOUT_SECONDS = 2

_RELAY_COLUMNS = """
    relay_result TEXT NOT NULL DEFAULT 'PENDING'
        CHECK (relay_result IN ('PENDING', 'ACCEPTED', 'REJECTED', 'UNAVAILABLE')),
    relay_status INTEGER,  -- Java's HTTP status, NULL if it gave none
    relay_code TEXT        -- the error code the agent got
"""

_SCHEMA = [
    """CREATE TABLE endpoints (
        machine_guid TEXT PRIMARY KEY,
        host_name TEXT,        -- NULL until an enrollment is seen
        os_version TEXT,
        agent_version TEXT,
        registration_id TEXT,  -- NULL until Java has accepted a request
        first_seen_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL
    )""",
    f"""CREATE TABLE telemetry (
        id INTEGER PRIMARY KEY,
        machine_guid TEXT NOT NULL REFERENCES endpoints (machine_guid),
        collected_at TEXT NOT NULL,
        received_at TEXT NOT NULL,
        cpu_percent REAL NOT NULL,
        memory_percent REAL NOT NULL,
        disk_percent REAL NOT NULL,
        uptime_seconds INTEGER NOT NULL,
        ip_address TEXT,
        {_RELAY_COLUMNS},
        UNIQUE (machine_guid, collected_at)
    )""",
    "CREATE INDEX telemetry_received_at ON telemetry (received_at)",
    f"""CREATE TABLE incidents (
        event_id TEXT PRIMARY KEY,
        machine_guid TEXT NOT NULL REFERENCES endpoints (machine_guid),
        registration_id TEXT NOT NULL,
        type TEXT NOT NULL,
        severity TEXT NOT NULL,
        dedup_key TEXT NOT NULL,
        occurred_at TEXT NOT NULL,
        source TEXT NOT NULL,
        evidence TEXT NOT NULL,
        received_at TEXT NOT NULL,
        {_RELAY_COLUMNS}
    )""",
]


class StoreError(Exception):
    """The database can't be used."""


class Store:
    def __init__(self, path, now):
        self._path = path
        self._now = now
        try:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            # Stays open and unused: closing the last connection would remove the WAL file each time.
            self._keep_open = self._connect(check_same_thread=False)
        except (OSError, sqlite3.Error) as error:
            raise StoreError(f"Can't open the database {path}: {error}") from None
        try:
            self._keep_open.execute("PRAGMA journal_mode = WAL")
            self._create_schema()
        except sqlite3.Error as error:
            self.close()
            raise StoreError(f"Can't use the database {path}: {error}") from None
        except StoreError:
            self.close()
            raise

    def close(self):
        self._keep_open.close()

    def _connect(self, **options):
        connection = sqlite3.connect(
            self._path, timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None, **options
        )
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA synchronous = NORMAL")  # safe with WAL
        return connection

    @contextmanager
    def _transaction(self):
        with closing(self._connect()) as connection:
            # IMMEDIATE takes the write lock now, so the busy timeout always applies.
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def _create_schema(self):
        with self._transaction() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == SCHEMA_VERSION:
                return
            if version != 0:
                raise StoreError(
                    f"The database {self._path} has schema version {version}, "
                    f"but this collector needs version {SCHEMA_VERSION}."
                )
            for statement in _SCHEMA:
                db.execute(statement)
            db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _seen(self, db, values):
        """Insert an unknown endpoint. A known one only gets a new last_seen_at."""
        now = utc_text(self._now())
        db.execute(
            """INSERT INTO endpoints
                   (machine_guid, host_name, os_version, agent_version, first_seen_at, last_seen_at)
               VALUES (:machine_guid, :host_name, :os_version, :agent_version, :now, :now)
               ON CONFLICT (machine_guid) DO UPDATE SET last_seen_at = max(last_seen_at, :now)""",
            {"host_name": None, "os_version": None, "agent_version": None, **values, "now": now},
        )
        return now

    # Before relaying

    def save_enroll(self, values):
        # A known endpoint keeps its stored identity until Java has accepted the new one.
        with self._transaction() as db:
            self._seen(db, values)

    def save_checkin(self, values):
        with self._transaction() as db:
            now = self._seen(db, values)
            db.execute(
                """INSERT INTO telemetry
                       (machine_guid, collected_at, received_at, cpu_percent, memory_percent,
                        disk_percent, uptime_seconds, ip_address)
                   VALUES (:machine_guid, :collected_at, :now, :cpu_percent, :memory_percent,
                           :disk_percent, :uptime_seconds, :ip_address)
                   ON CONFLICT (machine_guid, collected_at) DO UPDATE SET
                       received_at = excluded.received_at, cpu_percent = excluded.cpu_percent,
                       memory_percent = excluded.memory_percent, disk_percent = excluded.disk_percent,
                       uptime_seconds = excluded.uptime_seconds, ip_address = excluded.ip_address,
                       relay_result = 'PENDING', relay_status = NULL, relay_code = NULL""",
                {**values, "now": now},
            )

    def save_incident(self, values):
        # Like Java, a retry keeps the first submission. An eventId that belongs to another
        # endpoint changes nothing here; Java answers it with EVENT_ID_CONFLICT.
        with self._transaction() as db:
            now = self._seen(db, values)
            db.execute(
                """INSERT INTO incidents
                       (event_id, machine_guid, registration_id, type, severity, dedup_key,
                        occurred_at, source, evidence, received_at)
                   VALUES (:event_id, :machine_guid, :registration_id, :type, :severity, :dedup_key,
                           :occurred_at, :source, :evidence, :now)
                   ON CONFLICT (event_id) DO UPDATE SET
                       relay_result = 'PENDING', relay_status = NULL, relay_code = NULL
                       WHERE machine_guid = excluded.machine_guid""",
                {**values, "now": now},
            )

    # After relaying

    def record_enroll(self, values, result):
        if result.outcome != "ACCEPTED":
            return
        with self._transaction() as db:
            # The insert only matters if saving failed before the relay.
            self._seen(db, values)
            db.execute(
                """UPDATE endpoints SET host_name = :host_name, registration_id = :registration_id,
                       os_version = coalesce(:os_version, os_version),
                       agent_version = coalesce(:agent_version, agent_version)
                   WHERE machine_guid = :machine_guid""",
                {**values, "registration_id": result.registration_id.lower()},
            )

    def record_checkin(self, values, result):
        with self._transaction() as db:
            self._record(db, "telemetry", "collected_at", values, result)
            if result.outcome == "ACCEPTED":
                db.execute(
                    """UPDATE endpoints SET registration_id = :registration_id,
                           agent_version = coalesce(agent_version, :agent_version)
                       WHERE machine_guid = :machine_guid""",
                    values,
                )

    def record_incident(self, values, result):
        with self._transaction() as db:
            self._record(db, "incidents", "event_id", values, result)

    @staticmethod
    def _record(db, table, key, values, result):
        db.execute(
            f"""UPDATE {table} SET relay_result = ?, relay_status = ?, relay_code = ?
                WHERE machine_guid = ? AND {key} = ?""",
            (result.outcome, result.java_status, result.code, values["machine_guid"], values[key]),
        )

    def delete_old_telemetry(self, days):
        """Returns the number of deleted samples. Endpoints and incidents are kept."""
        limit = utc_text(self._now() - timedelta(days=days))
        with self._transaction() as db:
            return db.execute("DELETE FROM telemetry WHERE received_at < ?", (limit,)).rowcount
