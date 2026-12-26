"""The only place that starts other programs."""

import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Done:
    code: int
    out: bytes
    err: str


def run(command: list[str | Path], *, cwd: Path | None = None) -> Done:
    """A short program, to its end. It never reads our stdin: that may be somebody's protocol."""
    done = subprocess.run(
        [str(part) for part in command], cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True
    )
    return Done(done.returncode, done.stdout, done.stderr.decode("utf-8", "replace"))
