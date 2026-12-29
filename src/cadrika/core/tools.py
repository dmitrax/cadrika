"""How a module describes itself. The list of modules is in `cadrika.app` and nowhere else."""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Literal, Protocol

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict

from cadrika.core.model import Project
from cadrika.core.time import parse_clock


def _written(value: object) -> object:
    """Seconds as a number of JSON: the text of a number is exact, and the shortest there is."""
    return repr(value) if type(value) in (int, float) else value


def _clock(text: str) -> str:
    parse_clock(text)
    return text


# Checked with the other arguments, so that all mistakes are told at once.
Clock = Annotated[str, BeforeValidator(_written), AfterValidator(_clock)]


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, use_attribute_docstrings=True)


class Files(Protocol):
    """The folder of a project, to read from."""

    path: Path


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
    """One entry of the menu that every adapter shows.

    What `run` gets depends on the kind: `system` the arguments alone, `read` and `write` the
    project and the arguments, `job` a context for long work. A `write` changes the project it
    is given, which is a copy, and returns its answer: a dry run is the same call, not saved.
    `files` is a `read` that also gets the folder, for what lies beside the project file.
    `folder` is for the service itself. `changes` says whether the project may become another.
    """

    name: str
    summary: str
    kind: Literal["system", "read", "files", "write", "job", "folder"]
    arguments: type[Arguments]
    run: Callable[..., dict]
    changes: bool = False


@dataclass(frozen=True)
class Module:
    name: str
    tools: tuple[Tool, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Source:
    """The files a render reads for one media: a constant grid and sound at 48 kHz.

    `identity` names their content the same way on every machine, whatever the paths.
    """

    identity: str
    video: Path
    audio: Path | None
