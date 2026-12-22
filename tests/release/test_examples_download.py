"""The examples download from the network. These tests stand in for it with a local server."""

import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest
from local_server import Answer, Server, answer, chunked, load, serving


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    yield from serving(monkeypatch)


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
