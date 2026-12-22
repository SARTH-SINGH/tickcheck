"""The examples download from the network. These tests stand in for it with a local server."""

import contextlib
import importlib
import sys
import threading
import time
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


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    running = Server()
    thread = threading.Thread(target=running.http.serve_forever, args=(0.01,))
    thread.start()
    yield running
    running.http.shutdown()
    running.http.server_close()
    thread.join()


def refused(server: Server, tmp_path: Path, respond: Answer, reason: str, **limits: object) -> None:
    """The download fails for this reason and leaves nothing behind."""
    download = load("_download")
    server.answers["/file"] = respond
    with pytest.raises(download.DownloadError, match=reason):
        download.download(f"{server.url}/file", tmp_path / "file", **limits)
    assert list(tmp_path.iterdir()) == []


def test_a_download_is_kept_and_not_fetched_again(server: Server, tmp_path: Path) -> None:
    download = load("_download")
    server.answers["/file"] = answer(b"some data")

    for _ in range(2):
        path = download.download(f"{server.url}/file", tmp_path / "cache" / "file")
        assert path.read_bytes() == b"some data"

    assert server.requests == [("/file", "tickcheck-examples")]


def test_a_missing_file(server: Server, tmp_path: Path) -> None:
    refused(server, tmp_path, answer(b"nothing here", 404), "answered 404")


@pytest.mark.parametrize("status", [204, 206, 400, 429, 500])
def test_any_answer_but_200(server: Server, tmp_path: Path, status: int) -> None:
    refused(server, tmp_path, answer(b"", status), f"answered {status}")


def test_a_cut_off_download(server: Server, tmp_path: Path) -> None:
    refused(server, tmp_path, answer(b"half", length=8), "cut off after 4 of 8 bytes")


@pytest.mark.parametrize("chunks", [(b"half",), ()], ids=["after a chunk", "at once"])
def test_a_cut_off_download_of_no_stated_length(
    server: Server, tmp_path: Path, chunks: tuple[bytes, ...]
) -> None:
    refused(server, tmp_path, chunked(*chunks, finished=False), "cut off")


def test_a_finished_download_of_no_stated_length(server: Server, tmp_path: Path) -> None:
    download = load("_download")
    server.answers["/file"] = chunked(b"two ", b"chunks", finished=True)

    assert download.download(f"{server.url}/file", tmp_path / "f").read_bytes() == b"two chunks"


def test_an_answer_whose_end_cannot_be_told(server: Server, tmp_path: Path) -> None:
    def send(request: BaseHTTPRequestHandler) -> None:
        request.send_response(200)
        request.end_headers()
        request.wfile.write(b"is this all?")

    refused(server, tmp_path, send, "doesn't say how long")


def test_a_file_that_says_it_is_too_large(server: Server, tmp_path: Path) -> None:
    refused(server, tmp_path, answer(b"", length=10**12), "larger than", max_bytes=1000)


def test_a_file_that_turns_out_too_large(server: Server, tmp_path: Path) -> None:
    refused(server, tmp_path, chunked(b"x" * 2000, finished=True), "larger than", max_bytes=1000)


def test_a_server_that_stops_sending(server: Server, tmp_path: Path) -> None:
    def send(request: BaseHTTPRequestHandler) -> None:
        answer(b"a", length=100)(request)
        time.sleep(1)

    refused(server, tmp_path, send, "timed out", timeout=0.2)


def test_a_server_that_only_trickles(server: Server, tmp_path: Path) -> None:
    def send(request: BaseHTTPRequestHandler) -> None:
        answer(b"", length=100)(request)
        for _ in range(100):
            request.wfile.write(b"a")
            time.sleep(0.05)

    refused(server, tmp_path, send, "took longer than", deadline=0.3)


def test_no_server(tmp_path: Path) -> None:
    download = load("_download")
    with pytest.raises(download.DownloadError, match=r"127\.0\.0\.1:1"):
        download.download("http://127.0.0.1:1/file", tmp_path / "file", timeout=2)
