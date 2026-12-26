"""The only place that starts other programs, and the only one that stops them."""

import contextlib
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

KEPT_LINES = 200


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


class Child:
    """A long program in a process group of its own, both of its outputs read as they come."""

    def __init__(self, command: list[str | Path], on_line: Callable[[str], None]) -> None:
        group = (
            {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
            if sys.platform == "win32"
            else {"start_new_session": True}
        )
        self._process = subprocess.Popen(
            [str(part) for part in command],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            **group,
        )
        self._err: list[str] = []
        outputs = ((self._process.stdout, on_line), (self._process.stderr, self._keep))
        self._readers = [
            threading.Thread(target=self._read, args=output, daemon=True) for output in outputs
        ]
        for reader in self._readers:
            reader.start()

    @staticmethod
    def _read(stream, take: Callable[[str], None]) -> None:
        with stream:
            for line in stream:
                take(line.rstrip("\n"))

    def _keep(self, line: str) -> None:
        # The first lines name the cause, the last ones the end; a flood between them is dropped.
        if len(self._err) >= KEPT_LINES:
            del self._err[KEPT_LINES // 2]
        self._err.append(line)

    @property
    def pid(self) -> int:
        return self._process.pid

    @property
    def err(self) -> str:
        return "\n".join(self._err)

    def wait(self, seconds: float) -> int | None:
        """The exit code, or None when the program is still running."""
        try:
            code = self._process.wait(seconds)
        except subprocess.TimeoutExpired:
            return None
        for reader in self._readers:
            reader.join(5)
        return code

    def _signal(self, *, hard: bool) -> None:
        if self._process.poll() is not None:
            return
        if sys.platform == "win32":
            self._process.kill()
            return
        with contextlib.suppress(ProcessLookupError):
            os.killpg(self._process.pid, signal.SIGKILL if hard else signal.SIGTERM)

    def kill(self) -> None:
        """A program stuck in a loop does not answer SIGTERM, so a hung one gets no choice."""
        self._signal(hard=True)
        self.wait(5)

    def stop(self) -> None:
        """Ask first, for a program that still listens."""
        self._signal(hard=False)
        if self.wait(5) is None:
            self.kill()
