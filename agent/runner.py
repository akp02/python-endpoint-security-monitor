"""Run loop: enroll, then check in at every interval."""

import logging
import uuid

from agent import AGENT_VERSION
from agent.api_client import ServerUnavailable
from agent.health import utc_timestamp

log = logging.getLogger("agent")

BACKOFF_START_SECONDS = 1
BACKOFF_CAP_SECONDS = 60
ONCE_ENROLL_ATTEMPTS = 3


class AgentStopped(Exception):
    """The agent can't continue. The message tells the operator why."""


class Agent:
    def __init__(self, client, identity, collect_health, get_ip_address, now, wait, jitter, interval_seconds):
        self._client = client
        self._identity = identity
        self._collect_health = collect_health
        self._get_ip_address = get_ip_address
        self._now = now
        self._wait = wait
        self._jitter = jitter  # returns a number from 0 to 1
        self._interval_seconds = interval_seconds
        self._registration_id = None  # kept in memory only; the agent enrolls on every start

    def run_forever(self):
        self.enroll()
        while True:
            self.check_in()
            self._wait(self._interval_seconds)

    def run_once(self):
        self.enroll(ONCE_ENROLL_ATTEMPTS)
        if not self.check_in(ONCE_ENROLL_ATTEMPTS):
            raise AgentStopped("The check-in failed.")

    def enroll(self, max_attempts=None):
        """Enroll, retrying temporary problems (forever unless max_attempts is given)."""
        attempt = 1
        while True:
            problem = self._try_enroll()
            if problem is None:
                return
            if attempt == max_attempts:
                raise AgentStopped(f"Enrollment failed after {attempt} attempts: {problem}.")
            delay = self._backoff(attempt)
            log.warning("Enrollment failed (%s). Retrying in %.1f s.", problem, delay)
            self._wait(delay)
            attempt += 1

    def _try_enroll(self):
        """Returns None on success, or a description of a temporary problem."""
        try:
            response = self._client.enroll(self._identity.enroll_body())
        except ServerUnavailable as error:
            return str(error)
        if response.status in (200, 201):
            self._registration_id = _registration_id(response)
            log.info("Enrolled as %s (HTTP %d).", self._registration_id, response.status)
            return None
        if response.status >= 500 or _is(response, 409, "CONCURRENT_UPDATE"):
            return _describe(response)
        _stop_if_rejected(response)
        raise AgentStopped(f"Enrollment was refused: {_describe(response)}.")

    def _backoff(self, attempt):
        # Exponential, with the upper half random so agents don't all retry together.
        delay = min(BACKOFF_CAP_SECONDS, BACKOFF_START_SECONDS * 2 ** min(attempt - 1, 10))
        return delay * (0.5 + 0.5 * self._jitter())

    def check_in(self, max_enroll_attempts=None):
        """Send one fresh sample. Returns True only if the server accepted it (204)."""
        body = self._checkin_body()
        try:
            response = self._client.check_in(body)
            if _is(response, 404, "ENDPOINT_NOT_FOUND"):
                log.warning("The server doesn't know this endpoint. Enrolling again.")
                self.enroll(max_enroll_attempts)
                body["registrationId"] = self._registration_id
                response = self._client.check_in(body)
        except ServerUnavailable as error:
            log.warning("Check-in failed (%s). The next one will send a fresh sample.", error)
            return False

        if response.status == 204:
            log.info("Check-in accepted.")
            return True
        _stop_if_rejected(response)
        if response.status == 400:
            raise AgentStopped(f"The server rejected the check-in format: {_describe(response)}.")
        if response.status == 422:
            log.error(
                "Check-in validation failed: %s. If collectedAt is listed, "
                "check this PC's clock (time, time zone and synchronization).",
                "; ".join(response.errors) or _describe(response),
            )
        else:
            log.warning("Check-in failed: %s.", _describe(response))
        return False

    def _checkin_body(self):
        body = {
            "registrationId": self._registration_id,
            "machineGuid": self._identity.machine_guid,
            "agentVersion": AGENT_VERSION,
            "health": self._collect_health(),
            "collectedAt": utc_timestamp(self._now()),
        }
        ip_address = self._get_ip_address()
        if ip_address:
            body["ipAddress"] = ip_address
        return body


def _registration_id(response):
    value = response.body.get("registrationId")
    try:
        valid = str(uuid.UUID(value)) == value.lower()
    except (ValueError, AttributeError, TypeError):
        valid = False
    if not valid:
        raise AgentStopped(
            f"Unexpected enrollment response (HTTP {response.status}): no valid registrationId. "
            "Check that EAM_AGENT_SERVER_URL or serverUrl points to the right server."
        )
    return value


def _stop_if_rejected(response):
    """Problems that retrying can't fix, on enroll and on check-in."""
    if response.status == 401:
        raise AgentStopped("The server rejected the API key (401). Check EAM_AGENT_API_KEY or apiKey.")
    if _is(response, 409, "IDENTITY_MISMATCH"):
        raise AgentStopped(
            "IDENTITY_MISMATCH: this PC's identity contradicts the server's record. "
            "An admin must resolve it."
        )
    if _is(response, 409, "ENROLLMENT_CONFLICT"):
        raise AgentStopped(
            "ENROLLMENT_CONFLICT: this PC's host name matches another endpoint or is ambiguous. "
            "An admin must resolve it."
        )


def _is(response, status, code):
    return response.status == status and response.code == code


def _describe(response):
    parts = [f"HTTP {response.status}", response.code, response.detail, *response.errors]
    return ", ".join(part for part in parts if part)
