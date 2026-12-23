"""A local server that stands in for the data services, and a way to load the example scripts."""

import contextlib
import importlib
import sys
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType

import pytest

EXAMPLES = Path(__file__).parents[2] / "examples"

Answer = Callable[[BaseHTTPRequestHandler], None]


def load(name: str) -> ModuleType:
    if str(EXAMPLES) not in sys.path:
        sys.path.insert(0, str(EXAMPLES))
    return importlib.import_module(name)


def answer(
    body: bytes,
    status: int = 200,
    *,
    length: int | None = None,
    headers: tuple[tuple[str, str], ...] = (),
) -> Answer:
    """A response that says it is `length` bytes long, by default as long as it is."""

    def send(request: BaseHTTPRequestHandler) -> None:
        request.send_response(status)
        request.send_header("Content-Length", str(len(body) if length is None else length))
        for key, value in headers:
            request.send_header(key, value)
        request.end_headers()
        request.wfile.write(body)

    return send


def chunked(*chunks: bytes, finished: bool) -> Answer:
    """A response of no stated length. Unfinished, it stops without the closing chunk."""

    def send(request: BaseHTTPRequestHandler) -> None:
        request.send_response(200)
        request.send_header("Transfer-Encoding", "chunked")
        request.end_headers()
        for chunk in chunks:
            request.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
        if finished:
            request.wfile.write(b"0\r\n\r\n")

    return send


class Server:
    def __init__(self) -> None:
        self.answers: dict[str, Answer] = {}
        self.requests: list[tuple[str, str]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:
                outer.requests.append((self.path, self.headers["User-Agent"]))
                self.close_connection = True
                path = self.path if self.path in outer.answers else self.path.split("?")[0]
                # The client giving up is what some tests are about.
                with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                    outer.answers.get(path, answer(b"no such file", 404))(self)

            def log_message(self, *args: object) -> None:
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"


def serving(monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    """A running server, for a fixture to hand on. It is not a `conftest.py`, because a second
    module of that name hides the one in `tests/`, which other tests import from."""
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    running = Server()
    thread = threading.Thread(target=running.http.serve_forever, args=(0.01,))
    thread.start()
    yield running
    running.http.shutdown()
    running.http.server_close()
    thread.join()
