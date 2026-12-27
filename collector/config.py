"""Collector settings, read from environment variables."""

import hmac
import ipaddress
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from collector.auth import parse_key_hash, sha256

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HOST = "192.168.56.1"
DEFAULT_PORT = 5001
DEFAULT_JAVA_URL = "http://127.0.0.1:8080"
DEFAULT_RETENTION_DAYS = 30


class ConfigError(Exception):
    """Invalid configuration. The message never contains a key."""


@dataclass(frozen=True)
class Config:
    java_api_key: str = field(repr=False)  # key B, raw
    agent_key_digest: bytes | None = field(repr=False)  # SHA-256 of key A; None: every request gets 401
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    cert_file: str = str(ROOT / "certs" / "server.pem")
    key_file: str = str(ROOT / "certs" / "server.key")
    db_file: str = str(ROOT / "data" / "collector.db")
    java_url: str = DEFAULT_JAVA_URL
    retention_days: int = DEFAULT_RETENTION_DAYS


def load_config(environ):
    def get(name, default=None):
        return environ.get("EAM_COLLECTOR_" + name) or default

    java_api_key = _java_api_key(get("JAVA_API_KEY"))
    agent_key_digest = parse_key_hash(get("AGENT_KEY_SHA256"))
    if agent_key_digest and hmac.compare_digest(sha256(java_api_key.encode()), agent_key_digest):
        raise ConfigError("The agents' key and EAM_COLLECTOR_JAVA_API_KEY must be different keys.")
    return Config(
        java_api_key=java_api_key,
        agent_key_digest=agent_key_digest,
        host=_host(get("HOST", DEFAULT_HOST)),
        port=_whole_number("PORT", get("PORT", DEFAULT_PORT), 1, 65535),
        cert_file=_file("CERT_FILE", get("CERT_FILE", Config.cert_file)),
        key_file=_file("KEY_FILE", get("KEY_FILE", Config.key_file)),
        db_file=os.path.abspath(get("DB_FILE", Config.db_file)),
        java_url=_java_url(get("JAVA_URL", DEFAULT_JAVA_URL)),
        retention_days=_whole_number("RETENTION_DAYS", get("RETENTION_DAYS", DEFAULT_RETENTION_DAYS), 1, 3650),
    )


def _java_api_key(value):
    if not value:
        raise ConfigError("EAM_COLLECTOR_JAVA_API_KEY is required (the raw key for the Java app).")
    if not re.fullmatch(r"[\x21-\x7e]+", value):
        raise ConfigError(
            "EAM_COLLECTOR_JAVA_API_KEY must be printable ASCII without spaces or line breaks."
        )
    return value


def _host(value):
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError:
        raise ConfigError("EAM_COLLECTOR_HOST must be an IP address of this PC.") from None
    if address.is_unspecified or getattr(address, "ipv4_mapped", None) == ipaddress.IPv4Address(0):
        raise ConfigError(
            "EAM_COLLECTOR_HOST must be one specific address, not a wildcard (0.0.0.0 or ::)."
        )
    return str(address)


def _whole_number(name, value, low, high):
    try:
        number = int(value)
    except ValueError:
        number = None
    if number is None or not low <= number <= high:
        raise ConfigError(f"EAM_COLLECTOR_{name} must be a whole number from {low} to {high}.")
    return number


def _file(name, value):
    if not os.path.isfile(value):
        raise ConfigError(
            f"EAM_COLLECTOR_{name}: {value} does not exist. Create it with scripts\\make_lab_cert.py."
        )
    return os.path.abspath(value)


def _java_url(value):
    # The value is not echoed: a mistyped URL could contain credentials.
    error = ConfigError(
        "EAM_COLLECTOR_JAVA_URL must look like http://127.0.0.1:8080 "
        "(http or https, without a path, query or credentials)."
    )
    value = value.strip()
    try:
        parts = urlsplit(value)
        parts.port  # raises ValueError when it is not a valid port
        (parts.hostname or "").encode("idna")
    except ValueError:
        raise error from None
    if (
        parts.scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc
        or parts.path not in ("", "/") or "?" in value or "#" in value
    ):
        raise error
    if parts.scheme == "http" and not _is_loopback(parts.hostname):
        raise ConfigError(
            "EAM_COLLECTOR_JAVA_URL must use https. Plain http is only allowed to this PC, "
            "because it would expose the key."
        )
    return value.rstrip("/")


def _is_loopback(host):
    try:
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:  # any other name
        return False
