import socket
import ssl
import threading
from datetime import datetime, timezone

import pytest
import trustme

from agent.__main__ import main
from agent.api_client import ApiClient, ServerNotTrusted, ServerUnavailable
from agent.config import ConfigError, load_config

ID = "5d3508b7-335c-4bcb-b533-b7aed8ddba85"


@pytest.fixture(scope="module")
def ca():
    return trustme.CA()


@pytest.fixture(scope="module")
def other_ca():
    return trustme.CA()


@pytest.fixture
def ca_file(ca, tmp_path):
    path = tmp_path / "ca.pem"
    ca.cert_pem.write_to_path(path)
    return str(path)


def tls_context(certificate):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    certificate.configure_cert(context)
    return context


def run(server, api_key, ca_file, *arguments):
    environ = {"EAM_AGENT_SERVER_URL": server.url, "EAM_AGENT_API_KEY": api_key}
    if ca_file:
        environ["EAM_AGENT_CA_FILE"] = ca_file
    waits = []
    code = main(list(arguments), environ, waits.append)
    return code, waits


def test_works_with_the_right_ca_and_an_ip_san(make_server, ca, ca_file, api_key):
    server = make_server(tls_context(ca.issue_cert("127.0.0.1")))
    server.enrolled(ID)
    server.answer(204)
    assert run(server, api_key, ca_file, "--once")[0] == 0
    assert server.paths == ["enroll", "checkins"]
    assert server.requests[0].headers["X-API-Key"] == api_key


@pytest.mark.parametrize("problem", ["wrong CA", "default trust store", "wrong host", "expired"])
def test_untrusted_server_stops_before_the_key_is_sent(
    make_server, ca, other_ca, ca_file, api_key, caplog, problem
):
    certificate = {
        "wrong CA": lambda: other_ca.issue_cert("127.0.0.1"),
        "default trust store": lambda: ca.issue_cert("127.0.0.1"),
        "wrong host": lambda: ca.issue_cert("192.168.56.1"),
        "expired": lambda: ca.issue_cert("127.0.0.1", not_after=datetime(2020, 1, 1, tzinfo=timezone.utc)),
    }[problem]()
    server = make_server(tls_context(certificate))
    code, waits = run(server, api_key, None if problem == "default trust store" else ca_file)
    assert code == 1
    assert waits == []  # no retry
    assert server.requests == []
    assert "certificate could not be verified" in caplog.text


def test_untrusted_server_on_check_in_stops(make_server, ca, other_ca, ca_file, api_key, caplog):
    context = tls_context(ca.issue_cert("127.0.0.1"))
    server = make_server(context)
    server.enrolled(ID)
    # Close the connection after enrolling and present another CA's certificate on the next one.
    server.answers[0][2]["Connection"] = "close"
    server.on_request = lambda request: other_ca.issue_cert("127.0.0.1").configure_cert(context)
    code, waits = run(server, api_key, ca_file)
    assert code == 1
    assert waits == [1]  # only the CPU warm-up
    assert server.paths == ["enroll"]
    assert "certificate could not be verified" in caplog.text


def test_other_tls_errors_are_retryable(api_key, ca_file):
    with socket.create_server(("127.0.0.1", 0)) as listener:
        def answer_without_tls():
            connection, _ = listener.accept()
            with connection:
                connection.recv(4096)
                connection.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")

        threading.Thread(target=answer_without_tls, daemon=True).start()
        client = ApiClient(f"https://127.0.0.1:{listener.getsockname()[1]}", api_key, ca_file)
        with pytest.raises(ServerUnavailable, match="SSLError"):
            client.enroll({})


def test_ca_file_that_disappears_stops(api_key, tmp_path):
    client = ApiClient("https://127.0.0.1:9", api_key, str(tmp_path / "gone.pem"))
    with pytest.raises(ServerNotTrusted, match="EAM_AGENT_CA_FILE"):
        client.enroll({})


# --- configuration ---

def load(api_key, **values):
    return load_config({"EAM_AGENT_API_KEY": api_key, **values})


@pytest.mark.parametrize("url", [
    "http://192.168.56.1:5001", "http://collector.test:5001", "http://localhost.example.test",
    "http://127.0.0.1.example.test", "http://0.0.0.0:8080", "http://[fe80::1]:8080",
])
def test_http_to_another_host_is_refused(api_key, url):
    with pytest.raises(ConfigError, match="must use https"):
        load(api_key, EAM_AGENT_SERVER_URL=url)


@pytest.mark.parametrize("url", [
    "http://localhost:8080", "http://LOCALHOST:8080", "http://127.0.0.1:8080", "http://127.5.6.7",
    "http://[::1]:8080", "https://192.168.56.1:5001",
])
def test_http_to_loopback_and_https_are_allowed(api_key, url):
    assert load(api_key, EAM_AGENT_SERVER_URL=url).server_url == url


def test_ca_file_is_optional(api_key, ca_file):
    assert load(api_key).ca_file is None
    assert load(api_key, EAM_AGENT_CA_FILE=ca_file).ca_file == ca_file


def test_invalid_ca_file(api_key, tmp_path):
    with pytest.raises(ConfigError, match="does not exist"):
        load(api_key, EAM_AGENT_CA_FILE=str(tmp_path / "missing.pem"))
    with pytest.raises(ConfigError, match="does not exist or is not a file"):
        load(api_key, EAM_AGENT_CA_FILE=str(tmp_path))
    for content in ("", "not a certificate", "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n"):
        bad = tmp_path / "bad.pem"
        bad.write_text(content)
        with pytest.raises(ConfigError, match="not a readable PEM certificate"):
            load(api_key, EAM_AGENT_CA_FILE=str(bad))
