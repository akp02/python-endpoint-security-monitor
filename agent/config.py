"""Agent settings, read from environment variables."""

import ipaddress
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


class ConfigError(Exception):
    """Invalid configuration. The message never contains the API key."""


@dataclass(frozen=True)
class Config:
    server_url: str
    api_key: str = field(repr=False)
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS
    ca_file: str | None = None  # None: the default trust store


def load_config(environ):
    return Config(
        server_url=_server_url(environ.get("EAM_AGENT_SERVER_URL") or DEFAULT_SERVER_URL),
        api_key=_api_key(environ.get("EAM_AGENT_API_KEY")),
        interval_seconds=_interval(environ.get("EAM_AGENT_INTERVAL_SECONDS")),
        ca_file=_ca_file(environ.get("EAM_AGENT_CA_FILE")),
    )


def _server_url(value):
    # The value is not echoed: a mistyped URL could contain credentials.
    error = ConfigError(
        "EAM_AGENT_SERVER_URL must look like http://host:port "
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
            "EAM_AGENT_SERVER_URL must use https. Plain http is only allowed to this PC "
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


def _ca_file(value):
    if not value:
        return None
    if not os.path.isfile(value):
        raise ConfigError(f"EAM_AGENT_CA_FILE does not exist or is not a file: {value}")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    try:
        context.load_verify_locations(cafile=value)
    except OSError:  # includes ssl.SSLError
        pass
    if not context.cert_store_stats()["x509"]:
        raise ConfigError(f"EAM_AGENT_CA_FILE is not a readable PEM certificate: {value}")
    return os.path.abspath(value)


def _api_key(value):
    if not value:
        raise ConfigError("EAM_AGENT_API_KEY is required (the raw agent API key).")
    if not re.fullmatch(r"[\x21-\x7e]+", value):
        raise ConfigError(
            "EAM_AGENT_API_KEY must be printable ASCII without spaces or line breaks."
        )
    return value


def _interval(value):
    if not value:
        return DEFAULT_INTERVAL_SECONDS
    try:
        seconds = int(value)
    except ValueError:
        seconds = None
    if seconds is None or not MIN_INTERVAL_SECONDS <= seconds <= MAX_INTERVAL_SECONDS:
        raise ConfigError(
            "EAM_AGENT_INTERVAL_SECONDS must be a whole number "
            f"from {MIN_INTERVAL_SECONDS} to {MAX_INTERVAL_SECONDS}."
        )
    return seconds
