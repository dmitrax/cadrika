"""How a module describes itself. The list of modules is in `cadrika.app` and nowhere else."""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

from cadrika.core.model import Media, Project


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class JobContext(Protocol):
    """What long work may touch: the project, one way to change it, and its own folder."""

    folder: Path

    def project(self) -> Project: ...

    def commit(self, edit: Callable[[Project], dict]) -> dict: ...

    def progress(self, done: int, total: int) -> None: ...

    def cancelled(self) -> bool: ...

    def started(self, pid: int) -> None: ...


@dataclass(frozen=True)
class Tool:
    """`system` gets the arguments, `read` and `write` the project too, `job` a context.

    A `write` changes the project it is given, which is a copy, and returns its answer.
    """

    name: str
    summary: str
    kind: Literal["system", "read", "write", "job"]
    arguments: type[Arguments]
    run: Callable[..., dict]


@dataclass(frozen=True)
class Module:
    name: str
    tools: tuple[Tool, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Source:
    """The files a render reads for one media: a constant grid and sound at 48 kHz."""

    media: Media
    video: Path
    audio: Path | None

    @property
    def identity(self) -> str:
        """The same bytes on every machine, whatever the path."""
        return self.media.files[0].sha256
