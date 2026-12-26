"""The one layer every adapter talks to: a menu of tools, and one way to call them."""

import copy
from collections.abc import Callable, Iterable
from pathlib import Path

from pydantic import ValidationError

from cadrika.core.errors import CadrikaError
from cadrika.core.model import Project, Sheet, new_id
from cadrika.core.tools import Arguments, Module, Tool
from cadrika.store.folder import Call, ProjectFolder

__all__ = ["CadrikaError", "Service"]


class Create(Arguments):
    name: str


class Show(Arguments):
    pass


def _show(project: Project, _arguments: Show) -> dict:
    return {"project": project.model_dump(mode="json")}


class _Job:
    def __init__(self, folder: ProjectFolder, call: Call) -> None:
        self.folder = folder.path
        self._folder = folder
        self._call = call

    def project(self) -> Project:
        return self._folder.load()

    def commit(self, edit: Callable[[Project], dict]) -> dict:
        return self._folder.commit(edit, self._call)

    def progress(self, done: int, total: int) -> None:
        pass

    def cancelled(self) -> bool:
        return False

    def started(self, pid: int) -> None:
        pass


class Service:
    def __init__(self, modules: Iterable[Module]) -> None:
        own = Module(
            "project",
            (
                Tool("project.create", "Start a project in a folder", "write", Create, None),
                Tool("project.show", "The project as it is", "read", Show, _show),
            ),
        )
        self.tools = {tool.name: tool for module in (own, *modules) for tool in module.tools}

    def call(self, name: str, folder: Path, arguments: dict) -> dict:
        tool = self.tools.get(name)
        if tool is None:
            raise CadrikaError("no_tool", f"no tool {name}")
        try:
            asked = tool.arguments.model_validate(arguments)
        except ValidationError as error:
            details = [
                {"argument": ".".join(map(str, item["loc"])), "problem": item["msg"]}
                for item in error.errors()
            ]
            raise CadrikaError("bad_arguments", "see details", details=details) from None
        if tool.kind == "system":
            return tool.run(asked)
        project = ProjectFolder(folder)
        if name == "project.create":
            return self._create(project, asked)
        if tool.kind == "read":
            return tool.run(project.load(), asked)
        call = Call(name, asked.model_dump(mode="json"))
        if tool.kind == "write":
            return project.commit(lambda draft: tool.run(draft, asked), call)
        return tool.run(_Job(project, call), copy.deepcopy(asked))

    def _create(self, folder: ProjectFolder, asked: Create) -> dict:
        sheet = Sheet(id=new_id("sheet"), name="main")
        project = Project(id=new_id("project"), name=asked.name, sheets={sheet.id: sheet})
        folder.create(project)
        return {"revision": 0, "project": project.id, "sheet": sheet.id}
