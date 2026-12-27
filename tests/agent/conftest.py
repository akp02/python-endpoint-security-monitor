"""A real HTTP server on a random localhost port that plays back scripted answers."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

API_KEY = "test-key-DO-NOT-LEAK-123"


class StubServer:
    def __init__(self, tls_context=None):
        self.requests = []
        self.answers = []
        self.on_request = lambda request: None
        self.released = threading.Event()  # set at the end, so hanging handlers finish
        stub = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                request = SimpleNamespace(
                    path=self.path, headers=dict(self.headers), body=json.loads(raw)
                )
                stub.requests.append(request)
                stub.on_request(request)
                status, body, headers = stub.answers.pop(0)
                if status == "drop":
                    self.close_connection = True
                    return
                if status == "hang":
                    stub.released.wait(10)
                    self.close_connection = True
                    return
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                if status != 204:
                    self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if status != 204:
                    self.wfile.write(data)

            do_GET = do_CONNECT = lambda self: stub.requests.append(self.path)

            def log_message(self, *args):
                pass

        class Server(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):
                pass  # clients that give up on purpose

        self._server = Server(("127.0.0.1", 0), Handler)
        if tls_context:
            self._server.socket = tls_context.wrap_socket(self._server.socket, server_side=True)
        self.port = self._server.server_address[1]
        self.url = f"{'https' if tls_context else 'http'}://127.0.0.1:{self.port}"
        threading.Thread(target=self._server.serve_forever, args=(0.01,), daemon=True).start()

    def answer(self, status, body=None, **headers):
        self.answers.append((status, {} if body is None else body, headers))

    def problem(self, status, code, **extra):
        self.answer(status, {"status": status, "code": code, "detail": f"{code} detail", **extra})

    def enrolled(self, registration_id, status=201):
        self.answer(status, {
            "registrationId": registration_id, "status": "PENDING", "flags": [], "assetId": None,
        })

    @property
    def paths(self):
        return [request.path.rsplit("/", 1)[-1] for request in self.requests]

    def close(self):
        self.released.set()
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def make_server():
    servers = []

    def make(tls_context=None):
        servers.append(StubServer(tls_context))
        return servers[-1]

    yield make
    for server in servers:
        server.close()


@pytest.fixture
def server(make_server):
    return make_server()


@pytest.fixture
def api_key():
    return API_KEY


@pytest.fixture(autouse=True)
def key_never_leaks(caplog, capfd):
    """Every test also checks that the key is in no log record (all levels) and no output."""
    caplog.set_level("DEBUG")
    yield
    captured = capfd.readouterr()
    logged = "".join(
        record.getMessage() + str(record.exc_info or "")
        for when in ("setup", "call") for record in caplog.get_records(when)
    )
    assert API_KEY not in logged + captured.out + captured.err
