"""The project folder: `project.json` and what belongs to it."""

import json
from collections.abc import Callable
from pathlib import Path

from pydantic import ValidationError

from cadrika.core.checks import require_right
from cadrika.core.errors import CadrikaError
from cadrika.core.migrations import upgrade
from cadrika.core.model import Project
from cadrika.platform.files import write_atomic


def dump(project: Project) -> bytes:
    """One text for one project: the hash of it and a diff by eye depend on this."""
    text = json.dumps(project.model_dump(mode="json"), ensure_ascii=False, indent=1, sort_keys=True)
    return (text + "\n").encode()


def parse(data: bytes) -> Project:
    try:
        raw = json.loads(data)
    except ValueError as error:
        raise CadrikaError("not_a_project", f"the file is not JSON: {error}") from None
    try:
        return Project.model_validate(upgrade(raw))
    except ValidationError as error:
        details = [
            {"where": ".".join(map(str, item["loc"])), "message": item["msg"]}
            for item in error.errors()
        ]
        raise CadrikaError("wrong_project", "the file breaks the schema", details=details) from None


class ProjectFolder:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.file = path / "project.json"

    def create(self, project: Project) -> None:
        if self.file.exists():
            raise CadrikaError("project_exists", f"{self.file} is already a project")
        write_atomic(self.file, dump(project))

    def load(self) -> Project:
        try:
            data = self.file.read_bytes()
        except FileNotFoundError:
            raise CadrikaError(
                "no_project", f"{self.path} is not a project", hint="run project.create"
            ) from None
        return parse(data)

    def commit(self, edit: Callable[[Project], dict]) -> dict:
        project = self.load()
        answer = edit(project)
        require_right(project)
        project.revision += 1
        write_atomic(self.file, dump(project))
        return {"revision": project.revision, **answer}
