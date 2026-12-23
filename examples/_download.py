"""Downloads for the examples: with a time limit and a size limit, and whole or not at all."""

import os
import tempfile
import time
from collections.abc import Callable
from http.client import HTTPException, HTTPResponse
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

_USER_AGENT = "tickcheck-examples"
_BLOCK = 1 << 16


class DownloadError(Exception):
    """A file couldn't be downloaded. The message says which and why."""


def cache_folder() -> Path:
    """Where downloads are kept: `$TICKCHECK_CACHE`, or a folder in your home, never here."""
    chosen = os.environ.get("TICKCHECK_CACHE")
    return Path(chosen) if chosen else Path.home() / ".cache" / "tickcheck-examples"


def download(
    url: str,
    path: Path,
    *,
    timeout: float = 30,
    deadline: float = 900,
    max_bytes: int = 1 << 30,
) -> Path:
    """Save `url` as `path`, unless it is there already.

    `timeout` is the longest wait for the server to send anything, `deadline` the longest the
    whole download may take. Nothing is left at `path` unless every byte arrived.
    """
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, suffix=".part")
    part = Path(name)
    try:
        with os.fdopen(handle, "wb") as out:
            request = Request(url, headers={"User-Agent": _USER_AGENT})  # noqa: S310 (our URLs)
            with urlopen(request, timeout=timeout) as response:  # noqa: S310
                _copy(response, out.write, url, time.monotonic() + deadline, max_bytes)
        part.replace(path)
    except HTTPError as error:
        error.close()
        raise DownloadError(f"{url}: the server answered {error.code}") from error
    except HTTPException as error:
        raise DownloadError(f"{url}: the download was cut off ({error!r})") from error
    except OSError as error:  # Includes URLError and timeouts.
        raise DownloadError(f"{url}: {getattr(error, 'reason', error)}") from error
    finally:
        part.unlink(missing_ok=True)
    return path


def _copy(
    response: HTTPResponse,
    write: Callable[[bytes], object],
    url: str,
    until: float,
    max_bytes: int,
) -> None:
    if response.status != 200:
        raise DownloadError(f"{url}: the server answered {response.status}")
    stated = response.headers.get("Content-Length")
    expected = None if stated is None else int(stated)
    # Without a length or chunks, a connection that drops looks like the end of the file.
    if expected is None and not response.chunked:
        raise DownloadError(f"{url}: the server doesn't say how long the file is")
    if expected is not None and expected > max_bytes:
        raise DownloadError(f"{url}: {expected} bytes is larger than the limit of {max_bytes}")
    received = 0
    while block := response.read1(_BLOCK):
        received += len(block)
        if received > max_bytes:
            raise DownloadError(f"{url}: larger than the limit of {max_bytes} bytes")
        if time.monotonic() > until:
            raise DownloadError(f"{url}: the download took longer than allowed")
        write(block)
    if expected is not None and received != expected:
        raise DownloadError(f"{url}: cut off after {received} of {expected} bytes")
