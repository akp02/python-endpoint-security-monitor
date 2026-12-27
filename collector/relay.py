"""Relays agent requests to the Java app and decides which answers the agent may see."""

import json
import logging
import queue
import threading
from dataclasses import dataclass, field

import requests

from collector.validation import is_uuid

log = logging.getLogger("collector")

CONNECT_TIMEOUT_SECONDS = 2
READ_TIMEOUT_SECONDS = 6
# For the whole exchange, because a read timeout starts again with every byte received.
TOTAL_TIMEOUT_SECONDS = CONNECT_TIMEOUT_SECONDS + READ_TIMEOUT_SECONDS
MAX_RESPONSE_BYTES = 64 * 1024

SUCCESS = {"enroll": (200, 201), "checkins": (204,), "incidents": (200, 201)}
CONTRACT_ERRORS = {
    400: ("MALFORMED_JSON", "UNKNOWN_FIELD"),
    404: ("ENDPOINT_NOT_FOUND",),
    409: ("IDENTITY_MISMATCH", "ENROLLMENT_CONFLICT", "EVENT_ID_CONFLICT", "CONCURRENT_UPDATE"),
    422: ("VALIDATION_FAILED",),
}


@dataclass(frozen=True)
class RelayResult:
    outcome: str  # ACCEPTED, REJECTED or UNAVAILABLE
    java_status: int | None = None
    code: str | None = None
    content: bytes = field(default=b"", repr=False)  # Java's body, only when it may be passed on
    registration_id: str | None = None


class Relay:
    def __init__(self, java_url, api_key):
        self._url = java_url
        self._api_key = api_key

    def send(self, route, raw):
        """Send the agent's original bytes to the same path on the Java app."""
        answers = queue.SimpleQueue()
        # A thread of its own is the only way to limit the total time of a blocking exchange.
        threading.Thread(target=lambda: answers.put(self._post(route, raw)), daemon=True).start()
        try:
            status, content, problem = answers.get(timeout=TOTAL_TIMEOUT_SECONDS)
        except queue.Empty:
            status, content, problem = None, b"", "no complete answer in time"
        if problem:
            return self._unavailable(route, status, problem)
        return self._judge(route, status, content)

    def _post(self, route, raw):
        """Returns (status, content, problem). Never raises."""
        status = None
        try:
            with requests.Session() as session:  # sessions aren't thread-safe, so one per request
                session.trust_env = False  # no proxies and no .netrc
                with session.post(
                    f"{self._url}/api/agent/{route}", data=raw, stream=True, allow_redirects=False,
                    timeout=(CONNECT_TIMEOUT_SECONDS, READ_TIMEOUT_SECONDS),
                    headers={
                        "X-API-Key": self._api_key, "Content-Type": "application/json",
                        "Accept": "application/json, application/problem+json",
                        "Accept-Encoding": "identity",
                    },
                ) as response:
                    status = response.status_code
                    content = b""
                    for chunk in response.iter_content(8192):
                        content += chunk
                        if len(content) > MAX_RESPONSE_BYTES:
                            return status, b"", "the answer is too large"
                    return status, content, None
        except Exception as error:  # only the type: a message could quote the request
            return status, b"", type(error).__name__

    def _judge(self, route, status, content):
        if status == 401:
            log.error(
                "Java rejected the collector's own key (401). Check EAM_COLLECTOR_JAVA_API_KEY and "
                "that Java was started with the matching key hash. Agents get 503 until this is fixed."
            )
            return _result_unavailable(status)
        if status == 204 and status in SUCCESS[route]:
            return RelayResult("ACCEPTED", status)
        body = _json_object(content)
        if status in SUCCESS[route]:
            if body is None:
                return self._unavailable(route, status, "the body is not a JSON object")
            registration_id = body.get("registrationId") if route == "enroll" else None
            if route == "enroll" and not is_uuid(registration_id):
                return self._unavailable(route, status, "no valid registrationId")
            return RelayResult("ACCEPTED", status, None, content, registration_id)
        code = body.get("code") if body else None
        if code in CONTRACT_ERRORS.get(status, ()):
            log.warning("Java rejected a request to %s: HTTP %d %s.", route, status, code)
            return RelayResult("REJECTED", status, code, content)
        return self._unavailable(route, status, "not an answer from the contract")

    @staticmethod
    def _unavailable(route, status, problem):
        log.warning("No usable answer from Java for %s (HTTP %s): %s.", route, status or "-", problem)
        return _result_unavailable(status)


def _result_unavailable(status):
    return RelayResult("UNAVAILABLE", status, "UPSTREAM_UNAVAILABLE")


def _json_object(content):
    try:
        body = json.loads(content)
    except (ValueError, RecursionError):
        return None
    return body if isinstance(body, dict) else None
