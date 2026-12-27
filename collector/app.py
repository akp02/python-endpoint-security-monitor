"""The Flask app: authenticate, validate, store, relay, record the result."""

import json
import logging
from http import HTTPStatus

from flask import Flask, Response, request
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge

from collector import validation
from collector.auth import is_authorized

log = logging.getLogger("collector")

MAX_BODY_BYTES = 16 * 1024
UPSTREAM_DETAIL = "The server behind the collector gave no usable answer. Try again later."
# Everything else that goes wrong with a request (Flask raises it) is an INTERNAL_ERROR.
HTTP_ERRORS = {
    400: ("MALFORMED_JSON", "The request body is missing or unreadable"),
    404: ("NOT_FOUND", "The collector has no such path"),
    405: ("METHOD_NOT_ALLOWED", "Only POST is allowed"),
    413: ("PAYLOAD_TOO_LARGE", f"The request body is larger than {MAX_BODY_BYTES} bytes"),
}


def problem_json(status, code, detail, instance=None, **extra):
    body = {"type": "about:blank", "title": HTTPStatus(status).phrase, "status": status,
            "detail": detail, "code": code, **extra}
    if instance:
        body["instance"] = instance
    return json.dumps(body).encode()


def _problem(status, code, detail, **extra):
    return Response(
        problem_json(status, code, detail, request.path, **extra), status,
        content_type="application/problem+json",
    )


def create_app(agent_key_digest, store, relay, now):
    app = Flask("collector", static_folder=None)
    app.debug = False  # even if FLASK_DEBUG is set
    # One more than allowed: Werkzeug cuts a chunked body off at its limit without an error, so
    # read_body has to see that there was more.
    app.config["MAX_CONTENT_LENGTH"] = MAX_BODY_BYTES + 1
    app.url_map.merge_slashes = False  # no redirects

    @app.before_request
    def authenticate():
        # Runs before routing errors and before the body is read.
        if not is_authorized(request.headers.get("X-API-Key"), agent_key_digest):
            log.warning("401 for %s: missing or wrong API key.", request.remote_addr)
            return _problem(401, "UNAUTHORIZED", "A valid X-API-Key header is required.")

    def add_route(route, validate, save, record):
        def handle():
            raw = _read_body()
            values = validate(validation.parse_object(raw), now())
            _try_store(save, values)
            result = relay.send(route, raw)
            _try_store(record, values, result)
            return _answer(result)

        app.add_url_rule(
            f"/api/agent/{route}", route, handle, methods=["POST"], provide_automatic_options=False
        )

    add_route("enroll", validation.validate_enroll, store.save_enroll, store.record_enroll)
    add_route("checkins", validation.validate_checkin, store.save_checkin, store.record_checkin)
    add_route("incidents", validation.validate_incident, store.save_incident, store.record_incident)

    @app.after_request
    def log_request(response):
        path = request.path if response.status_code not in (401, 404) else "-"  # no unchecked text
        log.info("%s %s HTTP %d", request.remote_addr, path, response.status_code)
        return response

    @app.errorhandler(validation.MalformedJson)
    def malformed(error):
        return _problem(400, "MALFORMED_JSON", str(error))

    @app.errorhandler(validation.ValidationFailed)
    def invalid(error):
        log.warning("Invalid request: %s.", ", ".join(item["field"] for item in error.errors))
        return _problem(422, "VALIDATION_FAILED", str(error), errors=error.errors)

    @app.errorhandler(HTTPException)
    def http_error(error):
        if error.code not in HTTP_ERRORS:
            return unexpected(error)
        return _problem(error.code, *HTTP_ERRORS[error.code])

    @app.errorhandler(Exception)
    def unexpected(error):
        log.error("Unexpected error.", exc_info=error)
        return _problem(500, "INTERNAL_ERROR", "Unexpected collector error")

    return app


def _read_body():
    raw = request.get_data()
    if len(raw) > MAX_BODY_BYTES:
        raise RequestEntityTooLarge()
    return raw


def _try_store(operation, *arguments):
    """A broken store must not stop the relay, nor hide Java's answer from the agent."""
    try:
        operation(*arguments)
    except Exception as error:
        log.error("%s failed, continuing without it: %s: %s", operation.__name__, type(error).__name__, error)


def _answer(result):
    if result.outcome == "UNAVAILABLE":
        return _problem(503, "UPSTREAM_UNAVAILABLE", UPSTREAM_DETAIL)
    if result.java_status == 204:
        return Response(status=204)
    accepted = result.outcome == "ACCEPTED"
    return Response(
        result.content, result.java_status,
        content_type="application/json" if accepted else "application/problem+json",
    )
