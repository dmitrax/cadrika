"""Files from outside: fetched, or found in a folder, and never trusted without their sum."""

import hashlib
import shutil
import urllib.error
import urllib.request
from pathlib import Path

from cadrika.core.errors import CadrikaError

ATTEMPTS = 3


def sha256_of(path: Path) -> str:
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def fetch(url: str, target: Path, client: str, hint: str) -> None:
    # One of the vendors invites scripts but answers 403 to the name urllib gives itself.
    request = urllib.request.Request(url, headers={"User-Agent": client})
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with (
                urllib.request.urlopen(request, timeout=60) as data,
                open(target, "wb") as file,
            ):
                shutil.copyfileobj(data, file, 1 << 20)
            return
        except (urllib.error.URLError, OSError) as error:
            refused = isinstance(error, urllib.error.HTTPError) and error.code < 500
            if refused or attempt == ATTEMPTS:
                raise CadrikaError(
                    "download_failed", f"{url}: {error}", hint=hint, retryable=not refused
                ) from error


def require_sum(path: Path, url: str, sha256: str) -> None:
    actual = sha256_of(path)
    if actual != sha256:
        raise CadrikaError("wrong_sum", f"{url} has sha256 {actual}, expected {sha256}")


def find_copy(folder: Path, url: str, size: int, sha256: str) -> Path:
    """A kept file by its sum, whatever its name."""
    for path in sorted(folder.rglob("*")):
        if path.is_file() and path.stat().st_size == size and sha256_of(path) == sha256:
            return path
    raise CadrikaError("no_archive", f"no file in {folder} has the sum of {url}")
