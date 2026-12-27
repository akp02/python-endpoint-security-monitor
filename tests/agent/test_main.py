import _thread
import threading
import time

import pytest

from agent.__main__ import main
from agent.runner import AgentStopped

ID = "5d3508b7-335c-4bcb-b533-b7aed8ddba85"


@pytest.fixture
def environ(server, api_key):
    return {"EAM_AGENT_SERVER_URL": server.url, "EAM_AGENT_API_KEY": api_key}


def no_wait(seconds):
    pass


def test_once_success(server, environ):
    server.enrolled(ID)
    server.answer(204)
    assert main(["--once"], environ, no_wait) == 0
    assert server.paths == ["enroll", "checkins"]
    assert set(server.requests[1].body) == {
        "registrationId", "machineGuid", "collectedAt", "agentVersion", "health",  # no loopback ipAddress
    }


def test_once_failed_check_in(server, environ):
    server.enrolled(ID)
    server.answer(500)
    assert main(["--once"], environ, no_wait) == 1


@pytest.mark.parametrize("arguments", [[], ["--once"]])
def test_rejected_key_exits_with_a_message(server, environ, caplog, arguments):
    server.problem(401, "UNAUTHORIZED")
    assert main(arguments, environ, no_wait) == 1
    assert "Check EAM_AGENT_API_KEY" in caplog.text


def test_invalid_config_sends_nothing(server, environ, caplog):
    assert main([], {**environ, "EAM_AGENT_INTERVAL_SECONDS": "5"}, no_wait) == 2
    assert "from 10 to 240" in caplog.text
    assert server.requests == []


def end_worker(seconds):
    raise AgentStopped("end of test")  # ends the abandoned worker thread


def test_ctrl_c_during_a_wait(server, environ):
    server.enrolled(ID)
    server.answer(204)
    waiting_forever = threading.Event()

    def wait(seconds):
        if seconds == 60:  # the interval, not the CPU warm-up
            _thread.interrupt_main()
            waiting_forever.wait(10)
            end_worker(seconds)

    started = time.monotonic()
    assert main([], environ, wait) == 0
    assert time.monotonic() - started < 3
    waiting_forever.set()


@pytest.mark.parametrize("arguments, exit_code", [([], 0), (["--once"], 130)])
def test_ctrl_c_during_a_slow_request(server, environ, arguments, exit_code):
    server.answer("hang")
    server.on_request = lambda request: _thread.interrupt_main()
    started = time.monotonic()
    assert main(arguments, environ, end_worker) == exit_code
    assert time.monotonic() - started < 3
