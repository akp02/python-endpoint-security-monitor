import pytest

from collector.auth import is_authorized, parse_key_hash
from collector.config import ConfigError, load_config
from tests.collector.conftest import KEY_A, KEY_A_HASH, KEY_B, WRONG_KEY


@pytest.fixture
def load(tmp_path):
    certificate = tmp_path / "file.pem"
    certificate.write_text("not read here")

    def load(**values):
        environ = {
            "JAVA_API_KEY": KEY_B, "AGENT_KEY_SHA256": KEY_A_HASH,
            "CERT_FILE": str(certificate), "KEY_FILE": str(certificate), **values,
        }
        return load_config({"EAM_COLLECTOR_" + name: value for name, value in environ.items()})
    return load


def test_defaults(load):
    config = load()
    assert (config.host, config.port) == ("192.168.56.1", 5001)
    assert config.java_url == "http://127.0.0.1:8080"
    assert config.retention_days == 30
    assert config.db_file.endswith("data\\collector.db")


def test_repr_has_no_keys(load):
    text = repr(load())
    assert KEY_B not in text and KEY_A_HASH not in text and "digest" not in text


@pytest.mark.parametrize("host", [
    "0.0.0.0", "::", "0:0:0:0:0:0:0:0", "::ffff:0.0.0.0", "*", "0", "localhost", " ",
])
def test_wildcards_and_names_are_refused(load, host):
    with pytest.raises(ConfigError, match="EAM_COLLECTOR_HOST"):
        load(HOST=host)


@pytest.mark.parametrize("name, value", [
    ("PORT", "0"), ("PORT", "65536"), ("PORT", "x"), ("RETENTION_DAYS", "0"), ("RETENTION_DAYS", "1.5"),
    ("CERT_FILE", "missing.pem"), ("KEY_FILE", "missing.key"),
])
def test_invalid_values(load, name, value):
    with pytest.raises(ConfigError, match=name):
        load(**{name: value})


@pytest.mark.parametrize("url", [
    "http://192.168.56.1:8080", "http://localhost.example.test", "http://0.0.0.0:8080", "ftp://127.0.0.1",
    "http://127.0.0.1:x", "http://user:secret@127.0.0.1", "http://127.0.0.1/api", "http://127.0.0.1?x",
])
def test_java_url_is_refused(load, url):
    with pytest.raises(ConfigError, match="EAM_COLLECTOR_JAVA_URL") as error:
        load(JAVA_URL=url)
    assert "secret" not in str(error.value)


@pytest.mark.parametrize("url", ["http://localhost:8080", "http://[::1]:8080", "https://java.example.test"])
def test_java_url_is_allowed(load, url):
    assert load(JAVA_URL=url + "/").java_url == url


@pytest.mark.parametrize("key", ["", "with space", "line\nbreak", "ümlaut"])
def test_invalid_java_key(load, key):
    with pytest.raises(ConfigError, match="EAM_COLLECTOR_JAVA_API_KEY"):
        load(JAVA_API_KEY=key)


@pytest.mark.parametrize("change", [str, str.upper])
def test_the_same_key_twice_is_refused(load, change):
    with pytest.raises(ConfigError, match="different keys") as error:
        load(JAVA_API_KEY=KEY_A, AGENT_KEY_SHA256=change(KEY_A_HASH))
    assert KEY_A not in str(error.value)


@pytest.mark.parametrize("value", [None, "", "abc", KEY_A_HASH[:-1], KEY_A_HASH + "0", "g" * 64])
def test_unusable_hash_authorizes_nothing(value):
    digest = parse_key_hash(value)
    assert digest is None
    assert not is_authorized(KEY_A, digest)


def test_authorization():
    digest = parse_key_hash(f" {KEY_A_HASH.upper()} ")
    assert is_authorized(KEY_A, digest)
    for key in (None, "", WRONG_KEY, KEY_A + " ", KEY_A_HASH, "ÿ€"):
        assert not is_authorized(key, digest)
