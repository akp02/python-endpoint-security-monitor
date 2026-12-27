"""Parses and validates request bodies before they are stored.

Java gets the original bytes and stays the authority, so everything the two parsers could read
differently is refused here. Unknown fields are left for Java to reject.
"""

import json
import math
import re
from datetime import datetime, timedelta, timezone

MAX_DEPTH = 100
MAX_NUMBER_LENGTH = 1000  # Jackson's limit too
MAX_LONG = 2**63 - 1
MAX_EVIDENCE_BYTES = 2048
MAX_FUTURE = timedelta(minutes=5)
MAX_CHECKIN_AGE = timedelta(hours=24)
MAX_INCIDENT_AGE = timedelta(days=7)
INCIDENT_TYPES = ("FAILED_LOGON_BURST", "AUDIT_LOG_CLEARED", "LISTENING_PORT_CHANGE")
SEVERITIES = ("LOW", "MEDIUM", "HIGH", "CRITICAL")

_UUID = re.compile(r"[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}")
_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,9})?Z")


class MalformedJson(Exception):
    """400: not a JSON object that both sides read the same way."""


class ValidationFailed(Exception):
    """422, with a list of {field, message}."""

    def __init__(self, errors):
        super().__init__("Request validation failed")
        self.errors = errors


def utc_text(moment):
    """Fixed-width UTC text, so that text order is time order."""
    if moment.tzinfo is None:
        raise ValueError("A timezone-aware datetime is required.")
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def is_uuid(value):
    return isinstance(value, str) and _UUID.fullmatch(value) is not None


# --- JSON ---

def parse_object(raw):
    try:
        body = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_refuse,
            parse_int=_integer, parse_float=_float,
        )
        _check_tree(body)
    except (ValueError, RecursionError):  # includes invalid UTF-8 and lone surrogates
        raise MalformedJson("The request body is not valid JSON") from None
    if not isinstance(body, dict):
        raise MalformedJson("The request body must be a JSON object")
    return body


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def _refuse(constant):
    raise ValueError("NaN and Infinity are not JSON")


def _float(text):
    number = float(text)
    if len(text) > MAX_NUMBER_LENGTH or math.isinf(number):
        raise ValueError("number too large")
    return number


def _integer(text):
    _float(text)
    return int(text)


def _check_tree(body):
    """Limits the depth and refuses text that can't be stored. Iterative, so it can't overflow."""
    level = [body]
    for _ in range(MAX_DEPTH + 1):
        following = []
        for value in level:
            if isinstance(value, str):
                value.encode("utf-8")  # a lone surrogate raises a ValueError
            elif isinstance(value, dict):
                following.extend(value)
                following.extend(value.values())
            elif isinstance(value, list):
                following.extend(value)
        if not following:
            return
        level = following
    raise ValueError("nested too deeply")


# --- fields ---

class _Fields:
    """Reads fields one by one, normalizes them and collects the errors."""

    def __init__(self, body, prefix="", errors=None):
        self._body = body
        self._prefix = prefix
        self.errors = [] if errors is None else errors

    def _read(self, name, convert, required=True):
        value = self._body.get(name)
        if value is None:
            if required:
                self._error(name, "must not be null")
            return None
        try:
            return convert(value)
        except ValueError as error:
            self._error(name, str(error))
            return None

    def _error(self, name, message):
        self.errors.append({"field": self._prefix + name, "message": message})

    def uuid(self, name, required=True):
        def convert(value):
            if not is_uuid(value):
                raise ValueError("must be a valid UUID")
            return value.lower()
        return self._read(name, convert, required)

    def text(self, name, max_length, required=True):
        def convert(value):
            if not isinstance(value, str):
                raise ValueError("must be a string")
            if required and not value.strip():
                raise ValueError("must not be blank")
            if len(value) > max_length:
                raise ValueError(f"size must be between 0 and {max_length}")
            return value
        return self._read(name, convert, required)

    def choice(self, name, allowed):
        def convert(value):
            if value not in allowed:
                raise ValueError("must be " + " or ".join(allowed))
            return value
        return self._read(name, convert)

    def ip_address(self, name):
        def convert(value):
            # The same light check as Java's.
            if not isinstance(value, str) or not re.fullmatch(r"[0-9A-Fa-f:.]{1,45}", value):
                raise ValueError("must be an IPv4 or IPv6 address")
            return value
        return self._read(name, convert, required=False)

    def number(self, name, high, whole=False):
        def convert(value):
            if isinstance(value, bool) or not isinstance(value, int if whole else (int, float)):
                raise ValueError("must be a whole number" if whole else "must be a number")
            if not 0 <= value <= high:
                raise ValueError(f"must be between 0 and {high}")
            return value
        return self._read(name, convert)

    def timestamp(self, name, now, max_age, age_text):
        def convert(value):
            moment = None
            if isinstance(value, str) and _TIMESTAMP.fullmatch(value):
                try:
                    moment = datetime.fromisoformat(value)
                except ValueError:
                    pass
            if moment is None:
                raise ValueError("must be a UTC timestamp such as 2026-12-11T20:15:00Z")
            if not now - max_age <= moment <= now + MAX_FUTURE:
                raise ValueError(f"must be at most 5 minutes in the future and at most {age_text} in the past")
            return utc_text(moment)
        return self._read(name, convert)

    def nested(self, name):
        value = self._read(name, _json_object)
        return None if value is None else _Fields(value, f"{self._prefix}{name}.", self.errors)

    def evidence(self, name):
        def convert(value):
            text = json.dumps(_json_object(value), ensure_ascii=False, separators=(",", ":"))
            if len(text.encode("utf-8")) > MAX_EVIDENCE_BYTES:
                raise ValueError(f"must be at most {MAX_EVIDENCE_BYTES} bytes when serialized as compact JSON")
            return text
        return self._read(name, convert)

    def finish(self, values):
        if self.errors:
            raise ValidationFailed(self.errors)
        return values


def _json_object(value):
    if not isinstance(value, dict):
        raise ValueError("must be a JSON object")
    return value


# Each function returns the values to store, named like the database columns.

def validate_enroll(body, now):
    fields = _Fields(body)
    fields.uuid("directoryGuid", required=False)  # checked, but not stored
    return fields.finish({
        "host_name": fields.text("dnsHostName", 255),
        "machine_guid": fields.uuid("machineGuid"),
        "os_version": fields.text("osVersion", 255, required=False),
        "agent_version": fields.text("agentVersion", 50, required=False),
    })


def validate_checkin(body, now):
    fields = _Fields(body)
    values = {
        "registration_id": fields.uuid("registrationId"),
        "machine_guid": fields.uuid("machineGuid"),
        "collected_at": fields.timestamp("collectedAt", now, MAX_CHECKIN_AGE, "24 hours"),
        "agent_version": fields.text("agentVersion", 50),
        "ip_address": fields.ip_address("ipAddress"),
    }
    health = fields.nested("health")
    if health:
        values.update(
            cpu_percent=health.number("cpuPercent", 100),
            memory_percent=health.number("memoryPercent", 100),
            disk_percent=health.number("diskPercent", 100),
            uptime_seconds=health.number("uptimeSeconds", MAX_LONG, whole=True),
        )
    return fields.finish(values)


def validate_incident(body, now):
    fields = _Fields(body)
    return fields.finish({
        "event_id": fields.uuid("eventId"),
        "registration_id": fields.uuid("registrationId"),
        "machine_guid": fields.uuid("machineGuid"),
        "type": fields.choice("type", INCIDENT_TYPES),
        "severity": fields.choice("severity", SEVERITIES),
        "dedup_key": fields.text("dedupKey", 200),
        "occurred_at": fields.timestamp("occurredAt", now, MAX_INCIDENT_AGE, "7 days"),
        "source": fields.choice("source", ("AGENT",)),
        "evidence": fields.evidence("evidence"),
    })
