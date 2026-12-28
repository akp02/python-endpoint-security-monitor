"""HTTP client for the agent API (the Java app now, the Flask collector later)."""

import ssl
from dataclasses import dataclass, field

import requests

ENROLL_PATH = "/api/agent/enroll"
CHECKIN_PATH = "/api/agent/checkins"
CONNECT_TIMEOUT_SECONDS = 5
READ_TIMEOUT_SECONDS = 15
MAX_TEXT_LENGTH = 300


class ServerUnavailable(Exception):
    """No usable answer: connection error, timeout or broken response. Worth retrying."""


class ServerNotTrusted(Exception):
    """The server's certificate can't be verified, so nothing was sent. Not worth retrying."""


@dataclass(frozen=True)
class ApiResponse:
    status: int
    code: str = ""
    detail: str = ""
    errors: list = field(default_factory=list)  # "field: message" strings
    body: dict = field(default_factory=dict)


class ApiClient:
    def __init__(
        self, server_url, api_key, ca_file=None, timeout=(CONNECT_TIMEOUT_SECONDS, READ_TIMEOUT_SECONDS)
    ):
        self._server_url = server_url
        self._api_key = api_key
        self._timeout = timeout
        self._session = requests.Session()
        # Ignore proxy variables, .netrc and the like, so the key only goes to the server.
        self._session.trust_env = False
        self._session.verify = ca_file or True  # certificates are always verified
        self._session.headers["X-API-Key"] = api_key

    def enroll(self, body):
        return self._post(ENROLL_PATH, body)

    def check_in(self, body):
        return self._post(CHECKIN_PATH, body)

    def _post(self, path, body):
        try:
            # A redirect could send the key to another host, so it is never followed.
            response = self._session.post(
                self._server_url + path, json=body, timeout=self._timeout, allow_redirects=False
            )
        except requests.RequestException as error:
            # SSLError is a ConnectionError, so look for a failed verification first.
            reason = _verification_failure(error)
            if reason:
                raise ServerNotTrusted(
                    f"The server's certificate could not be verified ({reason}). "
                    "Check the CA file (EAM_AGENT_CA_FILE or caFile), the host in the server URL and this PC's clock."
                ) from None
            raise ServerUnavailable(type(error).__name__) from None
        except OSError:  # requests raises it when the CA file has disappeared
            raise ServerNotTrusted("The certificate file (EAM_AGENT_CA_FILE or caFile) can't be read.") from None
        return self._parse(response)

    def _parse(self, response):
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            body = {}
        errors = body.get("errors")
        return ApiResponse(
            status=response.status_code,
            code=self._clean(body.get("code")),
            detail=self._clean(body.get("detail")),
            errors=[
                f"{self._clean(item.get('field'))}: {self._clean(item.get('message'))}"
                for item in (errors if isinstance(errors, list) else [])
                if isinstance(item, dict)
            ],
            body=body,
        )

    def _clean(self, value):
        """Server text that is safe to log: one line, limited length, never the key."""
        if not isinstance(value, str):
            return ""
        text = value.replace(self._api_key, "[key]")
        return "".join(c if c.isprintable() else " " for c in text)[:MAX_TEXT_LENGTH]


def _verification_failure(error):
    """The reason if a certificate check caused this error, or None."""
    while error is not None:
        if isinstance(error, ssl.SSLCertVerificationError):
            return error.verify_message
        error = error.__cause__ or error.__context__
    return None
