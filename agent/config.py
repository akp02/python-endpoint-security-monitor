"""Agent settings, read from environment variables or from a JSON file (--config)."""

import ipaddress
import json
import os
import re
import ssl
from dataclasses import dataclass, field
from urllib.parse import urlsplit

DEFAULT_SERVER_URL = "http://127.0.0.1:8080"
DEFAULT_INTERVAL_SECONDS = 60
MIN_INTERVAL_SECONDS = 10
# The server reports an endpoint as STALE after 5 minutes, so stay below that.
MAX_INTERVAL_SECONDS = 240
FILE_KEYS = {"serverUrl": str, "apiKey": str, "caFile": str, "intervalSeconds": int, "logFile": str}


class ConfigError(Exception):
    """Invalid configuration. The message never contains the API key."""


@dataclass(frozen=True)
class Config:
    server_url: str
    api_key: str = field(repr=False)
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS
    ca_file: str | None = None  # None: the default trust store
    log_file: str | None = None  # None: console only


def load_config(environ):
    return Config(
        server_url=_server_url(environ.get("EAM_AGENT_SERVER_URL"), "EAM_AGENT_SERVER_URL"),
        api_key=_api_key(environ.get("EAM_AGENT_API_KEY"), "EAM_AGENT_API_KEY"),
        interval_seconds=_interval(environ.get("EAM_AGENT_INTERVAL_SECONDS"), "EAM_AGENT_INTERVAL_SECONDS"),
        ca_file=_ca_file(environ.get("EAM_AGENT_CA_FILE"), "EAM_AGENT_CA_FILE"),
    )


def load_config_file(path):
    values = _read_file(path)
    interval = values.get("intervalSeconds")
    return Config(
        server_url=_server_url(values.get("serverUrl"), "serverUrl"),
        api_key=_api_key(values.get("apiKey"), "apiKey"),
        interval_seconds=_interval(None if interval is None else str(interval), "intervalSeconds"),
        ca_file=_ca_file(values.get("caFile"), "caFile"),
        log_file=os.path.abspath(values["logFile"]) if values.get("logFile") else None,
    )


def _read_file(path):
    # No parser message and no unknown names or values: they could contain the API key.
    try:
        with open(path, encoding="utf-8-sig") as file:  # accepts a BOM
            pairs = json.load(file, object_pairs_hook=_Pairs)
    except OSError as error:
        raise ConfigError(f"The config file can't be read ({type(error).__name__}): {path}") from None
    except (ValueError, RecursionError):
        raise ConfigError(f"The config file is not valid UTF-8 JSON: {path}") from None
    if not isinstance(pairs, _Pairs):
        raise ConfigError(f"The config file must contain one JSON object: {path}")
    values = dict(pairs)
    if len(values) != len(pairs) or not values.keys() <= FILE_KEYS.keys():
        raise ConfigError(
            f"The config file has an unknown or repeated key. Allowed, once each: {', '.join(FILE_KEYS)}."
        )
    for name, value in values.items():
        if type(value) is not FILE_KEYS[name]:  # not isinstance: True is an int
            kind = "a whole number" if FILE_KEYS[name] is int else "a string"
            raise ConfigError(f"{name} must be {kind}.")
    return values


class _Pairs(list):
    """A JSON object as (name, value) pairs, so repeated names can be seen."""


# In the functions below, name is what the setting is called where it came from.

def _server_url(value, name):
    value = value or DEFAULT_SERVER_URL
    # The value is not echoed: a mistyped URL could contain credentials.
    error = ConfigError(
        f"{name} must look like http://host:port "
        "(http or https, without a path, query or credentials)."
    )
    value = value.strip()
    try:
        parts = urlsplit(value)
        parts.port  # raises ValueError when it is not a valid port
        (parts.hostname or "").encode("idna")  # rejects malformed host names
    except ValueError:
        raise error from None
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or "@" in parts.netloc
        or parts.path not in ("", "/")
        or "?" in value
        or "#" in value
    ):
        raise error
    if parts.scheme == "http" and not _is_loopback(parts.hostname):
        raise ConfigError(
            f"{name} must use https. Plain http is only allowed to this PC "
            "(localhost, 127.0.0.0/8 or ::1), because it would expose the API key."
        )
    return value.rstrip("/")


def _is_loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:  # any other name
        return False


def _ca_file(value, name):
    if not value:
        return None
    if not os.path.isfile(value):
        raise ConfigError(f"{name} does not exist or is not a file: {value}")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    try:
        context.load_verify_locations(cafile=value)
    except OSError:  # includes ssl.SSLError
        pass
    if not context.cert_store_stats()["x509"]:
        raise ConfigError(f"{name} is not a readable PEM certificate: {value}")
    return os.path.abspath(value)


def _api_key(value, name):
    if not value:
        raise ConfigError(f"{name} is required (the raw agent API key).")
    if not re.fullmatch(r"[\x21-\x7e]+", value):
        raise ConfigError(f"{name} must be printable ASCII without spaces or line breaks.")
    return value


def _interval(value, name):
    if not value:
        return DEFAULT_INTERVAL_SECONDS
    try:
        seconds = int(value)
    except ValueError:
        seconds = None
    if seconds is None or not MIN_INTERVAL_SECONDS <= seconds <= MAX_INTERVAL_SECONDS:
        raise ConfigError(
            f"{name} must be a whole number "
            f"from {MIN_INTERVAL_SECONDS} to {MAX_INTERVAL_SECONDS}."
        )
    return seconds
