import pytest

from agent.config import Config, ConfigError, load_config

KEY = "test-key-DO-NOT-LEAK-123"


def load(**values):
    return load_config({"EAM_AGENT_API_KEY": KEY, **values})


def test_defaults():
    assert load() == Config("http://127.0.0.1:8080", KEY, 60)


def test_custom_values():
    config = load(EAM_AGENT_SERVER_URL="https://192.168.56.1:5001/", EAM_AGENT_INTERVAL_SECONDS="30")
    assert config.server_url == "https://192.168.56.1:5001"
    assert config.interval_seconds == 30


@pytest.mark.parametrize("value", ["10", "240"])
def test_interval_bounds_are_allowed(value):
    assert load(EAM_AGENT_INTERVAL_SECONDS=value).interval_seconds == int(value)


@pytest.mark.parametrize("value", ["9", "241", "0", "-5", "abc", "30.5"])
def test_invalid_interval(value):
    with pytest.raises(ConfigError, match="from 10 to 240"):
        load(EAM_AGENT_INTERVAL_SECONDS=value)


@pytest.mark.parametrize("value", [
    "127.0.0.1:8080", "ftp://host", "http://", "http://host:notaport", "http://host:99999",
    "http://user:secret@host", "http://host/api", "http://host?x=1", "http://host#x", "http://a..b",
])
def test_invalid_url_is_not_echoed(value):
    with pytest.raises(ConfigError, match="EAM_AGENT_SERVER_URL") as caught:
        load(EAM_AGENT_SERVER_URL=value)
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize("environ", [{}, {"EAM_AGENT_API_KEY": ""}])
def test_key_is_required(environ):
    with pytest.raises(ConfigError, match="EAM_AGENT_API_KEY is required"):
        load_config(environ)


@pytest.mark.parametrize("bad", [KEY + "\n", KEY + " x", KEY + "\u00e9"])
def test_invalid_key_is_not_echoed(bad):
    with pytest.raises(ConfigError) as caught:
        load_config({"EAM_AGENT_API_KEY": bad})
    assert KEY not in str(caught.value)


def test_key_is_not_in_repr():
    assert KEY not in repr(load())
