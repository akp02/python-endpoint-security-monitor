import socket

import pytest

from agent.api_client import ApiClient, ServerUnavailable


@pytest.fixture
def client(server, api_key):
    return ApiClient(server.url, api_key)


def test_sends_key_and_json_to_the_agent_paths(server, client, api_key):
    server.answer(200)
    server.answer(204)
    client.enroll({"a": 1})
    client.check_in({"b": 2})
    assert [request.path for request in server.requests] == ["/api/agent/enroll", "/api/agent/checkins"]
    assert [request.body for request in server.requests] == [{"a": 1}, {"b": 2}]
    for request in server.requests:
        assert request.headers["X-API-Key"] == api_key
        assert request.headers["Content-Type"] == "application/json"


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_redirects_are_not_followed(server, make_server, client, status):
    target = make_server()
    server.answer(status, Location=target.url + "/api/agent/enroll")
    assert client.enroll({}).status == status
    assert target.requests == []


def test_proxy_variables_are_ignored(server, make_server, client, monkeypatch):
    proxy = make_server()
    for name in ("HTTP_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, proxy.url)
    monkeypatch.setenv("NO_PROXY", "")
    server.answer(204)
    assert client.check_in({}).status == 204
    assert proxy.requests == []


@pytest.mark.parametrize("body", [b"<html>Bad gateway</html>", b"", b"[1]", b'"text"', b"\xff\xfe"])
def test_error_bodies_that_are_not_problem_details(server, client, body):
    server.answer(502, body)
    response = client.enroll({})
    assert (response.status, response.code, response.errors, response.body) == (502, "", [], {})


def test_problem_details_are_parsed(server, client):
    server.problem(422, "VALIDATION_FAILED", errors=[{"field": "collectedAt", "message": "too old"}, "junk"])
    response = client.check_in({})
    assert response.code == "VALIDATION_FAILED"
    assert response.errors == ["collectedAt: too old"]


def test_server_text_is_cleaned(server, client, api_key):
    server.answer(400, {"code": api_key, "detail": f"bad\r\nkey {api_key}" + "x" * 1000})
    response = client.enroll({})
    assert response.code == "[key]"
    assert response.detail.startswith("bad  key [key]x") and len(response.detail) == 300


def test_connection_refused(api_key):
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))  # bound but not listening
        with pytest.raises(ServerUnavailable) as caught:
            ApiClient(f"http://127.0.0.1:{unused.getsockname()[1]}", api_key, timeout=(0.2, 0.2)).enroll({})
    assert api_key not in str(caught.value)


@pytest.mark.parametrize("failure", ["drop", "hang"])
def test_dropped_connection_and_timeout(server, api_key, failure):
    server.answer(failure)
    with pytest.raises(ServerUnavailable):
        ApiClient(server.url, api_key, timeout=(1, 0.1)).enroll({})


def test_key_is_not_in_repr(client, api_key):
    assert api_key not in repr(client)
