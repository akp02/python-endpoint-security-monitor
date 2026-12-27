"""HTTPS server: Werkzeug's threaded server with strict limits on slow clients.

The listening socket stays plain. Each connection is wrapped when it is accepted, but its TLS
handshake runs in the worker thread, so a client that stalls only holds its own thread.
"""

import io
import logging
import socket
import ssl
import time

from werkzeug.serving import ThreadedWSGIServer, WSGIRequestHandler

from collector.app import problem_json

log = logging.getLogger("collector")

HANDSHAKE_TIMEOUT_SECONDS = 5
REQUEST_TIMEOUT_SECONDS = 10  # headers and body together
WRITE_TIMEOUT_SECONDS = 5
# After an early answer (401, 413) the rest of the request is read and thrown away, or closing would
# reset the connection before the client has read the answer. Limited in bytes and in time.
DRAIN_TIMEOUT_SECONDS = 1
DRAIN_MAX_BYTES = 64 * 1024


def tls_context(cert_file, key_file):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert_file, key_file)
    return context


class _RequestStream(io.RawIOBase):
    """Reads the connection until one deadline for the whole request."""

    def __init__(self, connection):
        self._connection = connection
        self._deadline = time.monotonic() + REQUEST_TIMEOUT_SECONDS
        self.finished = False

    def readable(self):
        return True

    def readinto(self, buffer):
        if self.finished:
            # The answer is on its way. Werkzeug's own drain would accept up to 10 GB here.
            return 0
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("The request took too long")
        self._connection.settimeout(remaining)
        try:
            return self._connection.recv_into(buffer)
        finally:
            self._connection.settimeout(WRITE_TIMEOUT_SECONDS)


class _Handler(WSGIRequestHandler):
    def setup(self):
        self.request.settimeout(HANDSHAKE_TIMEOUT_SECONDS)
        self.request.do_handshake()
        super().setup()
        self.rfile.close()
        self._stream = _RequestStream(self.connection)
        self.rfile = io.BufferedReader(self._stream)

    def end_headers(self):
        self._stream.finished = True
        super().end_headers()

    def send_error(self, code, message=None, explain=None):
        """Requests that aren't valid HTTP never reach the app. Answer them in the same format."""
        content = problem_json(400, "MALFORMED_JSON", "The request is not valid HTTP")
        self.request_version = "HTTP/1.1"  # it may not have been parsed
        self.send_response(400)
        self.send_header("Content-Type", "application/problem+json")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(content)

    def version_string(self):
        return "collector"

    def log_request(self, code="-", size="-"):
        pass  # the app logs its requests

    def log(self, type, message, *args):
        # The original message can quote the request, so it is not logged.
        log.warning("Bad or incomplete request from %s.", self.client_address[0])


class CollectorServer(ThreadedWSGIServer):
    allow_reuse_address = False  # on Windows it would let two programs share the port

    def __init__(self, host, port, app, context):
        super().__init__(host, port, app, _Handler)
        self.ssl_context = context  # set afterwards, or Werkzeug would wrap the listening socket

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def get_request(self):
        connection, address = super().get_request()
        try:
            return self.ssl_context.wrap_socket(
                connection, server_side=True, do_handshake_on_connect=False
            ), address
        except OSError:  # already gone; socketserver ignores this connection
            connection.close()
            raise

    def shutdown_request(self, request):
        try:
            request.shutdown(socket.SHUT_WR)  # ends TLS too, so recv now returns the raw bytes
            _drain(request)
        except (OSError, ValueError):
            pass
        self.close_request(request)

    def handle_error(self, request, client_address):
        log.warning("Connection from %s failed.", client_address[0], exc_info=log.isEnabledFor(logging.DEBUG))

    def log(self, type, message, *args):
        log.error("Server error while handling a request.")


def _drain(connection):
    deadline = time.monotonic() + DRAIN_TIMEOUT_SECONDS
    unread = DRAIN_MAX_BYTES
    while unread > 0 and (remaining := deadline - time.monotonic()) > 0:
        connection.settimeout(remaining)
        data = connection.recv(min(unread, 8192))
        if not data:
            return
        unread -= len(data)
