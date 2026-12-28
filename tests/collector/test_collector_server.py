import json
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from agent import __main__ as agent_main
from collector import __main__ as collector_main
from collector import server
from collector.server import CollectorServer, tls_context
from tests.collector.conftest import KEY_A, KEY_A_HASH, KEY_B, WRONG_KEY, checkin_body

ROOT = Path(__file__).parents[2]


def head(key, *headers, route="checkins"):
    lines = [f"POST /api/agent/{route} HTTP/1.1", "Host: collector", f"X-API-Key: {key}", *headers, "", ""]
    return "\r\n".join(lines).encode()


def read_answer(connection):
    data = b""
    try:
        while chunk := connection.recv(4096):
            data += chunk
    except ssl.SSLEOFError:  # closed without a TLS goodbye
        pass
    return data


def seconds_until_closed(connection):
    """How long the server keeps the TCP connection after this moment."""
    start = time.monotonic()
    try:
        while connection.recv(4096):
            pass
    except OSError:
        pass
    return time.monotonic() - start


# --- TLS ---

def test_only_tls_1_2_or_later(collector, certs):
    assert tls_context(certs.cert, certs.key).minimum_version == ssl.TLSVersion.TLSv1_2
    for version in (ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3):
        context = ssl.create_default_context(cafile=certs.ca)
        context.minimum_version = context.maximum_version = version
        with socket.create_connection(("127.0.0.1", collector.port)) as plain:
            with context.wrap_socket(plain, server_hostname="127.0.0.1") as connection:
                assert connection.version() == version.name.replace("_", ".")


def test_plain_http_gets_no_answer(collector, java):
    with socket.create_connection(("127.0.0.1", collector.port), timeout=5) as plain:
        plain.sendall(head(KEY_A, "Content-Length: 2") + b"{}")
        try:
            data = plain.recv(4096)
        except ConnectionError:
            data = b""
    assert b"HTTP/" not in data
    assert java.requests == []


def test_port_can_not_be_shared(collector, certs):
    with pytest.raises((SystemExit, OSError)):
        CollectorServer("127.0.0.1", collector.port, None, tls_context(certs.cert, certs.key))


# --- slow and broken clients ---

def test_stalled_clients_do_not_block_others(collector):
    silent = [socket.create_connection(("127.0.0.1", collector.port)) for _ in range(5)]  # no handshake
    no_headers = collector.connect()
    no_headers.sendall(b"POST /api/agent/checkins HTTP/1.1\r\n")
    no_body = collector.connect()
    no_body.sendall(head(KEY_A, "Content-Length: 500") + b"{")
    try:
        start = time.monotonic()
        assert collector.post("checkins", checkin_body()).status_code == 204
        assert time.monotonic() - start < 3  # well before any stalled client times out
    finally:
        for connection in [*silent, no_headers, no_body]:
            connection.close()


def test_stalled_handshake_is_closed(collector, monkeypatch):
    monkeypatch.setattr(server, "HANDSHAKE_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr(server, "DRAIN_TIMEOUT_SECONDS", 0.2)
    with socket.create_connection(("127.0.0.1", collector.port), timeout=5) as connection:
        assert seconds_until_closed(connection) < 3


def test_one_deadline_for_the_whole_request(collector, java, monkeypatch):
    monkeypatch.setattr(server, "REQUEST_TIMEOUT_SECONDS", 0.5)
    with collector.connect() as connection:
        connection.sendall(head(KEY_A, "Content-Length: 5000"))
        start = time.monotonic()
        try:
            while time.monotonic() - start < 5:  # one byte at a time, never silent for long
                connection.sendall(b" ")
                time.sleep(0.05)
        except OSError:
            pass
        assert time.monotonic() - start < 4
    assert java.requests == []


def test_incomplete_body_is_not_used(collector, java):
    raw = json.dumps(checkin_body()).encode()
    with collector.connect() as connection:
        connection.sendall(head(KEY_A, f"Content-Length: {len(raw) + 10}") + raw)
        connection.shutdown(socket.SHUT_WR)
    time.sleep(0.2)
    assert java.requests == []
    assert collector.rows("telemetry") == []


@pytest.mark.parametrize("request_bytes", [
    b"nonsense\r\n\r\n", b"GET / HTTP/9.9\r\n\r\n", b"POST /" + b"x" * 70000 + b" HTTP/1.1\r\n\r\n",
    b"POST / HTTP/1.1\r\n" + b"A: b\r\n" * 200 + b"\r\n",
    b"POST / X-API-Key: " + WRONG_KEY.encode() + b"\r\n\r\n",  # must not be logged either
])
def test_invalid_http_gets_the_same_error_format(collector, request_bytes):
    with collector.connect() as connection:
        connection.sendall(request_bytes)
        answer = read_answer(connection)
    header, _, body = answer.partition(b"\r\n\r\n")
    assert header.startswith(b"HTTP/1.1 400 ")
    assert json.loads(body)["code"] == "MALFORMED_JSON"
    assert WRONG_KEY.encode() not in answer
    assert b"Python" not in header and b"Werkzeug" not in header


# --- early answers ---

@pytest.mark.parametrize("key, length, status", [(WRONG_KEY, 16000, 401), (KEY_A, 50000, 413)])
def test_early_answer_arrives_although_the_body_is_unread(collector, key, length, status):
    for _ in range(10):  # a reset would only lose the answer sometimes
        with collector.connect() as connection:
            connection.sendall(head(key, f"Content-Length: {length}"))
            time.sleep(0.02)  # the body arrives after the answer has been sent
            connection.sendall(b"x" * length)
            assert read_answer(connection).startswith(f"HTTP/1.1 {status} ".encode())


def test_401_does_not_wait_for_the_body(collector):
    with collector.connect() as connection:
        connection.sendall(head(WRONG_KEY, "Content-Length: 16000"))
        start = time.monotonic()
        assert connection.recv(4096).startswith(b"HTTP/1.1 401 ")
        assert time.monotonic() - start < 1


def drain_time(send):
    """Runs the server's drain against a real client socket."""
    listener = socket.create_server(("127.0.0.1", 0))
    client = socket.create_connection(listener.getsockname())
    accepted, _ = listener.accept()
    stop = threading.Event()

    def run():
        try:
            while not stop.is_set():
                send(client)
        except OSError:
            pass

    thread = threading.Thread(target=run)
    thread.start()
    start = time.monotonic()
    try:
        server._drain(accepted)
    except TimeoutError:
        pass
    elapsed = time.monotonic() - start
    stop.set()
    for item in (accepted, client, listener):
        item.close()
    thread.join()
    return elapsed


def test_drain_is_limited_in_time(monkeypatch):
    monkeypatch.setattr(server, "DRAIN_TIMEOUT_SECONDS", 0.3)
    assert 0.2 < drain_time(lambda client: (client.sendall(b"x"), time.sleep(0.02))) < 2
    assert 0.2 < drain_time(lambda client: time.sleep(0.02)) < 2


def test_drain_is_limited_in_bytes(monkeypatch):
    monkeypatch.setattr(server, "DRAIN_TIMEOUT_SECONDS", 30)
    assert drain_time(lambda client: client.sendall(b"x" * 65536)) < 5


def test_dripping_client_without_a_key_is_cut_off(collector, monkeypatch):
    monkeypatch.setattr(server, "DRAIN_TIMEOUT_SECONDS", 0.3)
    with collector.connect() as connection:
        connection.sendall(head(WRONG_KEY, "Content-Length: 100000000"))
        start = time.monotonic()
        try:
            while time.monotonic() - start < 6:
                connection.sendall(b"x")
                time.sleep(0.05)
        except OSError:
            pass
        assert time.monotonic() - start < 4


# --- command line and cleanup ---

def environ(certs, tmp_path, **changes):
    values = {"JAVA_API_KEY": KEY_B, "AGENT_KEY_SHA256": KEY_A_HASH, "CERT_FILE": certs.cert,
              "KEY_FILE": certs.key, "HOST": "127.0.0.1", "DB_FILE": str(tmp_path / "main.db"), **changes}
    return {"EAM_COLLECTOR_" + name: value for name, value in values.items()}


def test_same_keys_refuse_to_start(certs, tmp_path, caplog):
    assert collector_main.main(environ(certs, tmp_path, JAVA_API_KEY=KEY_A)) == 2
    assert "different keys" in caplog.text


def test_unusable_certificate_refuses_to_start(certs, tmp_path, caplog):
    assert collector_main.main(environ(certs, tmp_path, KEY_FILE=certs.ca)) == 2
    assert "can't be loaded" in caplog.text


def test_unusable_database_refuses_to_start(certs, tmp_path):
    assert collector_main.main(environ(certs, tmp_path, DB_FILE=str(tmp_path))) == 1


def test_busy_port_refuses_to_start(collector, certs, tmp_path, caplog):
    assert collector_main.main(environ(certs, tmp_path, PORT=str(collector.port))) == 1
    assert "can't listen" in caplog.text


def test_missing_hash_warns_loudly(certs, tmp_path, caplog, monkeypatch):
    monkeypatch.setattr(CollectorServer, "serve_forever", lambda self: self.server_close())
    with socket.create_server(("127.0.0.1", 0)) as free:  # a fixed port can be reserved by Windows
        port = free.getsockname()[1]
    assert collector_main.main(environ(certs, tmp_path, AGENT_KEY_SHA256="", PORT=str(port))) == 0
    assert "every request will get 401" in caplog.text


def test_python_m_collector(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "collector"], cwd=ROOT, capture_output=True, text=True, timeout=30,
        env={"SystemRoot": "C:\\Windows", "EAM_COLLECTOR_HOST": "0.0.0.0", "EAM_COLLECTOR_JAVA_API_KEY": KEY_B},
    )
    assert result.returncode == 2
    assert "wildcard" in result.stderr


def test_cleanup_runs_at_startup_and_daily(clock, tmp_path):
    calls = []

    class FakeStore:
        def delete_old_telemetry(self, days):
            calls.append(days)
            if len(calls) == 1:
                raise OSError("disk full")  # must not end the loop
            return 0

    waits = []
    collector_main.run_cleanup(FakeStore(), 7, lambda seconds: waits.append(seconds) or len(waits) == 3)
    assert calls == [7, 7, 7]
    assert waits == [86400] * 3


# --- end to end ---

def run_agent(collector, monkeypatch, key=KEY_A):
    monkeypatch.setattr(agent_main, "local_ip_address", lambda url: "192.168.56.101")
    return agent_main.main(["--once"], {
        "EAM_AGENT_SERVER_URL": collector.url, "EAM_AGENT_API_KEY": key, "EAM_AGENT_CA_FILE": collector.certs.ca,
    }, wait=lambda seconds: None)


@pytest.fixture
def real_time(clock):
    """The agent uses the real clock, so the collector has to as well."""
    clock.moment = collector_main.utc_now()


def test_real_agent_through_the_collector(collector, java, monkeypatch, real_time):
    assert run_agent(collector, monkeypatch) == 0
    assert [request.path for request in java.requests] == ["/api/agent/enroll", "/api/agent/checkins"]
    sent = json.loads(java.requests[1].raw)
    [row] = collector.rows("telemetry")
    [endpoint] = collector.rows("endpoints")
    assert row["machine_guid"] == endpoint["machine_guid"] == sent["machineGuid"].lower()
    assert row["cpu_percent"] == sent["health"]["cpuPercent"]
    assert (row["ip_address"], row["relay_result"]) == ("192.168.56.101", "ACCEPTED")
    assert endpoint["registration_id"] == sent["registrationId"]


def test_real_agent_survives_a_401_from_java(collector, java, monkeypatch, real_time, caplog):
    def wrong_key_b_at_first(request):
        if len(java.requests) == 1:
            return 401, {"code": "UNAUTHORIZED"}, {}
        return java.accept(request)
    java.answer = wrong_key_b_at_first
    assert run_agent(collector, monkeypatch) == 0
    assert "Retrying" in caplog.text


def test_real_agent_stops_when_its_own_key_is_wrong(collector, java, monkeypatch, real_time, caplog):
    assert run_agent(collector, monkeypatch, WRONG_KEY) == 1
    assert "Check EAM_AGENT_API_KEY" in caplog.text
    assert java.requests == []
