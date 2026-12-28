import json
import logging
import traceback

import pytest
import trustme

from agent import __main__ as agent_main
from agent.config import Config, ConfigError, load_config_file

ID = "5d3508b7-335c-4bcb-b533-b7aed8ddba85"


@pytest.fixture
def write(tmp_path, api_key):
    path = tmp_path / "config.json"

    def write(encoding="utf-8", **values):
        path.write_text(json.dumps({"apiKey": api_key, **values}), encoding=encoding)
        return str(path)

    return write


def no_wait(seconds):
    pass


# --- rules ---

def test_defaults(write, api_key):
    assert load_config_file(write()) == Config("http://127.0.0.1:8080", api_key, 60, None, None)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_all_values_with_and_without_a_bom(write, tmp_path, api_key, encoding):
    ca_file = tmp_path / "ca.pem"
    trustme.CA().cert_pem.write_to_path(ca_file)
    log_file = str(tmp_path / "agent.log")
    path = write(encoding, serverUrl="https://192.168.56.1:5001/", caFile=str(ca_file),
                 intervalSeconds=30, logFile=log_file)
    assert load_config_file(path) == Config("https://192.168.56.1:5001", api_key, 30, str(ca_file), log_file)


@pytest.mark.parametrize("values, message", [
    ({"serverUrl": "http://192.168.56.1:5001"}, "serverUrl must use https"),
    ({"serverUrl": "https://user:secret@host"}, "serverUrl must look like"),
    ({"serverUrl": None}, "serverUrl must be a string"),
    ({"apiKey": ""}, "apiKey is required"),
    ({"apiKey": 5}, "apiKey must be a string"),
    ({"apiKey": "two words"}, "apiKey must be printable ASCII"),
    ({"caFile": "missing.pem"}, "caFile does not exist"),
    ({"intervalSeconds": 9}, "intervalSeconds must be a whole number from 10 to 240"),
    ({"intervalSeconds": 0}, "intervalSeconds must be a whole number from 10 to 240"),
    ({"intervalSeconds": 241}, "intervalSeconds must be a whole number from 10 to 240"),
    ({"intervalSeconds": "60"}, "intervalSeconds must be a whole number"),
    ({"intervalSeconds": 60.0}, "intervalSeconds must be a whole number"),
    ({"intervalSeconds": True}, "intervalSeconds must be a whole number"),
    ({"logFile": []}, "logFile must be a string"),
    ({"verify": False}, "unknown or repeated key"),
])
def test_invalid_values(write, api_key, values, message):
    with pytest.raises(ConfigError, match=message) as caught:
        load_config_file(write(**values))
    assert api_key not in str(caught.value) and "secret" not in str(caught.value)


@pytest.mark.parametrize("content, message", [
    ('{"apiKey": "KEY"', "not valid UTF-8 JSON"),
    ('{"apiKey": "KEY"} x', "not valid UTF-8 JSON"),
    ('{"apiKey": "KEY\n"}', "not valid UTF-8 JSON"),
    ("[" * 100_000, "not valid UTF-8 JSON"),
    ("", "not valid UTF-8 JSON"),
    ('["KEY"]', "one JSON object"),
    ('"KEY"', "one JSON object"),
    ('{"KEY": "apiKey"}', "unknown or repeated key"),
    ('{"apiKey": "KEY", "apiKey": "KEY"}', "unknown or repeated key"),
    ('{"apiKey": {"KEY": 1}}', "apiKey must be a string"),
])
def test_bad_files_never_show_the_key(tmp_path, api_key, content, message):
    path = tmp_path / "config.json"
    path.write_text(content.replace("KEY", api_key))
    with pytest.raises(ConfigError, match=message) as caught:
        load_config_file(str(path))
    # The traceback includes chained parser errors, which could quote the file's content.
    assert api_key not in "".join(traceback.format_exception(caught.value))


def test_other_encodings_are_refused(tmp_path, api_key):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"apiKey": api_key}), encoding="utf-16")
    with pytest.raises(ConfigError, match="not valid UTF-8 JSON"):
        load_config_file(str(path))


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="can't be read"):
        load_config_file(str(tmp_path / "missing.json"))
    with pytest.raises(ConfigError, match="can't be read"):
        load_config_file(str(tmp_path))


# --- command line ---

def test_environment_is_ignored(server, write, api_key):
    server.enrolled(ID)
    server.answer(204)
    environ = {"EAM_AGENT_SERVER_URL": "not a url", "EAM_AGENT_API_KEY": "other",
               "EAM_AGENT_INTERVAL_SECONDS": "1", "EAM_AGENT_CA_FILE": "missing"}
    path = write(serverUrl=server.url)
    assert agent_main.main(["--config", path, "--once"], environ, no_wait) == 0
    assert server.requests[0].headers["X-API-Key"] == api_key


@pytest.mark.parametrize("path", ["", "missing.json"])
def test_no_fallback_to_the_environment(server, api_key, path):
    environ = {"EAM_AGENT_SERVER_URL": server.url, "EAM_AGENT_API_KEY": api_key}
    assert agent_main.main(["--config", path, "--once"], environ, no_wait) == 2
    assert server.requests == []


# --- log file ---

def test_log_file_and_console(server, write, tmp_path, api_key, caplog):
    log_file = tmp_path / "agent.log"
    path = write(serverUrl=server.url, logFile=str(log_file))
    handlers = list(logging.getLogger().handlers)
    server.enrolled(ID)
    server.answer(204)
    assert agent_main.main(["--config", path, "--once"], {}, no_wait) == 0
    server.problem(401, "UNAUTHORIZED", errors=[{"field": api_key, "message": api_key}])
    assert agent_main.main(["--config", path], {}, no_wait) == 1
    text = log_file.read_text("utf-8")  # the second run appended
    for message in ("Check-in accepted.", "Check EAM_AGENT_API_KEY or apiKey"):
        assert message in text and message in caplog.text
    assert "DEBUG" not in text
    assert api_key not in text
    assert logging.getLogger().handlers == handlers


def test_log_file_that_cannot_be_opened(server, write, tmp_path, caplog):
    path = write(serverUrl=server.url, logFile=str(tmp_path / "missing" / "agent.log"))
    assert agent_main.main(["--config", path], {}, no_wait) == 2
    assert "logFile can't be opened" in caplog.text
    assert server.requests == []


@pytest.fixture
def log_file(tmp_path):
    path = tmp_path / "agent.log"
    handler = agent_main._open_log_file(str(path))
    yield path
    logging.getLogger().removeHandler(handler)
    handler.close()


def test_rotation_keeps_three_files_of_one_megabyte(log_file):
    for number in range(4200):
        logging.getLogger("agent").info("%06d %s", number, "x" * 1000)
    files = sorted(path.name for path in log_file.parent.iterdir())
    assert files == ["agent.log", "agent.log.1", "agent.log.2"]
    assert all(path.stat().st_size <= 1024 * 1024 for path in log_file.parent.iterdir())
    assert "004199 " in log_file.read_text()


def test_nothing_is_lost_while_another_program_reads_the_log(log_file):
    log_file.write_text("x" * 1024 * 1024)
    log = logging.getLogger("agent")
    with open(log_file):  # Windows can't rename an open file
        log.info("first")
        log.info("second")
    assert log_file.read_text().count("INFO") == 2
    log.info("third")
    assert log_file.read_text().count("INFO") == 1
