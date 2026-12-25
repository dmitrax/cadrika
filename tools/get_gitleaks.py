"""Download the pinned gitleaks, check its sha256 and unpack the one binary.

Usage: get_gitleaks.py DIR

The sums are those of the release page. A wrong sum or an unknown system is an error:
the guard must not run a tool nobody checked.
"""

import hashlib
import io
import platform
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

VERSION = "8.30.1"
URL = "https://github.com/gitleaks/gitleaks/releases/download"
ARCHIVES = {
    ("Linux", "x86_64"): (
        "linux_x64.tar.gz",
        "551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb",
    ),
    ("Darwin", "arm64"): (
        "darwin_arm64.tar.gz",
        "b40ab0ae55c505963e365f271a8d3846efbc170aa17f2607f13df610a9aeb6a5",
    ),
    ("Windows", "AMD64"): (
        "windows_x64.zip",
        "d29144deff3a68aa93ced33dddf84b7fdc26070add4aa0f4513094c8332afc4e",
    ),
}


def choose(system: str, machine: str) -> tuple[str, str]:
    if (system, machine) not in ARCHIVES:
        sys.exit(f"get_gitleaks: no pinned build for {system} {machine}")
    return ARCHIVES[system, machine]


def unpack(archive: bytes, name: str, sha256: str, folder: Path) -> Path:
    actual = hashlib.sha256(archive).hexdigest()
    if actual != sha256:
        sys.exit(f"get_gitleaks: {name} has sha256 {actual}, expected {sha256}")
    if name.endswith(".zip"):
        binary = "gitleaks.exe"
        with zipfile.ZipFile(io.BytesIO(archive)) as packed:
            data = packed.read(binary)
    else:
        binary = "gitleaks"
        with tarfile.open(fileobj=io.BytesIO(archive)) as packed:
            member = packed.extractfile(binary)
            if member is None:
                sys.exit(f"get_gitleaks: {binary} in {name} is not a file")
            data = member.read()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / binary
    target.write_bytes(data)
    target.chmod(0o755)
    return target


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: get_gitleaks.py DIR")
    name, sha256 = choose(platform.system(), platform.machine())
    url = f"{URL}/v{VERSION}/gitleaks_{VERSION}_{name}"
    with urllib.request.urlopen(url, timeout=60) as answer:
        archive = answer.read()
    print(f"get_gitleaks: {unpack(archive, name, sha256, Path(sys.argv[1]))}")


if __name__ == "__main__":
    main()
