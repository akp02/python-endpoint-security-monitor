"""Shared fixtures: a settable clock, test keys and a check that no key ever leaks."""

import hashlib
import json
import socket
import sqlite3
import ssl
import threading
from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
import requests

from collector.__main__ import build_server
from collector.auth import parse_key_hash
from collector.config import Config
from collector.server import tls_context
from collector.store import Store
from scripts.make_lab_cert import create_certificates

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


class StubJava:
    """A real HTTP server. `answer` is (status, body, headers) or a function of the request."""

    def __init__(self):
        self.requests = []
        self.answer = None  # None: accept everything
        self.on_request = lambda request: None
        self.released = threading.Event()  # set at the end, so hanging handlers finish
        stub = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                request = SimpleNamespace(path=self.path, headers=dict(self.headers), raw=raw)
                stub.requests.append(request)
                stub.on_request(request)
                answer = stub.answer or stub.accept
                status, body, headers = answer(request) if callable(answer) else answer
                self.close_connection = True
                if status == "drop":
                    return
                if status == "hang":
                    stub.released.wait(20)
                    return
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                if status != 204:
                    self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if status == 200 and headers.get("X-Drip"):
                    while not stub.released.wait(0.05):
                        self.wfile.write(b" ")
                elif status != 204:
                    self.wfile.write(data)

            do_GET = do_CONNECT = lambda self: stub.requests.append(self.path)

            def log_message(self, *args):
                pass

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            request_queue_size = 64

            def handle_error(self, request, client_address):
                pass

        self._server = Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, args=(0.01,), daemon=True).start()

    @staticmethod
    def accept(request):
        if request.path.endswith("checkins"):
            return 204, None, {}
        if request.path.endswith("enroll"):
            return 201, {"registrationId": REGISTRATION, "status": "PENDING", "flags": [], "assetId": None}, {}
        return 201, {"id": 1, "status": "OPEN"}, {}

    def problem(self, status, code=None):
        body = {"status": status, "detail": "from Java"} | ({"code": code} if code else {})
        self.answer = (status, body, {"Content-Type": "application/problem+json"})

    def close(self):
        self.released.set()
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def java():
    stub = StubJava()
    yield stub
    stub.close()


@pytest.fixture(scope="session")
def certs(tmp_path_factory):
    directory = tmp_path_factory.mktemp("certs")
    names = ("ca.pem", "server.pem", "server.key")
    for name, content in zip(names, create_certificates()):
        (directory / name).write_bytes(content)
    return SimpleNamespace(ca=str(directory / names[0]), cert=str(directory / names[1]), key=str(directory / names[2]))


class RunningCollector:
    def __init__(self, config, certs, clock):
        self.certs = certs
        self.config = config
        self.store = Store(config.db_file, clock)
        self._server = build_server(config, self.store, tls_context(certs.cert, certs.key), clock)
        self.port = self._server.port
        self.url = f"https://127.0.0.1:{self.port}"
        threading.Thread(target=self._server.serve_forever, args=(0.01,), daemon=True).start()

    def post(self, route, body=None, key=KEY_A, method="POST", path=None, **options):
        """`body` can be a dict or the raw bytes."""
        data = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
        headers = {"Content-Type": "application/json"} | ({"X-API-Key": key} if key else {})
        with requests.Session() as session:
            session.trust_env = False
            return session.request(
                method, self.url + (path or f"/api/agent/{route}"), data=options.pop("data", data),
                headers=headers, verify=self.certs.ca, timeout=15, allow_redirects=False, **options,
            )

    def connect(self):
        """A TLS connection for hand-written requests."""
        plain = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        return ssl.create_default_context(cafile=self.certs.ca).wrap_socket(plain, server_hostname="127.0.0.1")

    def rows(self, table):
        with closing(sqlite3.connect(self.config.db_file)) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY 1")]

    def close(self):
        self._server.shutdown()
        self.store.close()


@pytest.fixture
def make_collector(java, certs, clock, tmp_path):
    running = []

    def make(**changes):
        settings = {
            "java_api_key": KEY_B, "agent_key_digest": parse_key_hash(KEY_A_HASH), "host": "127.0.0.1",
            "port": 0, "db_file": str(tmp_path / f"collector{len(running)}.db"), "java_url": java.url, **changes,
        }
        running.append(RunningCollector(Config(**settings), certs, clock))
        return running[-1]

    yield make
    for collector in running:
        collector.close()


@pytest.fixture
def collector(make_collector):
    return make_collector()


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
