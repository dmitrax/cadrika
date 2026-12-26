"""The one layer every adapter talks to: a menu of tools, and one way to call them."""

from collections.abc import Callable, Iterable
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from cadrika.core import checks, time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Project, Sheet, new_id
from cadrika.core.sheets import only
from cadrika.core.tools import Arguments, Module, Tool
from cadrika.store.folder import Call, ProjectFolder

__all__ = ["CadrikaError", "Options", "Service"]


class Options(Arguments):
    """What every tool that changes a project takes beside its own arguments."""

    dry_run: bool = False
    """tell what would change and change nothing"""
    expected_revision: int | None = None
    """refuse when the project is at another revision"""
    key: str | None = None
    """a name for this request: repeated, it is made once"""
    batch: str | None = None
    """edits with the same name are undone together"""
    agent: str | None = None
    """the name of the agent that asks, when it is not a person"""


class Nothing(Arguments):
    pass


class Create(Arguments):
    name: str = Field(min_length=1)


class Show(Arguments):
    sheet: str | None = None
    cursor: int = Field(0, ge=0)
    """the number of the first clip to show, as `next` of the page before"""
    limit: int = Field(100, ge=1, le=1000)


class Undo(Arguments):
    named: str | None = None
    """take back this batch, even from under later edits when they do not touch it"""


def _create(folder: ProjectFolder, _call: Call, asked: Create) -> dict:
    sheet = Sheet(id=new_id("sheet"), name="main")
    project = Project(id=new_id("project"), name=asked.name, sheets={sheet.id: sheet})
    folder.create(project)
    return {"revision": 0, "changed": True, "project": project.id, "sheet": sheet.id}


def _show(project: Project, asked: Show) -> dict:
    """The project in short and one page of clips: a long call does not fit into one answer."""
    report = checks.check(project)
    answer = {
        "revision": project.revision,
        "project": {"id": project.id, "name": project.name},
        "media": [
            {
                "id": media.id,
                "name": media.files[0].name,
                "length": time.format_clock(media.src_duration),
                "rate": media.grid.rate,
                "size": [media.video.width, media.video.height],
                "sound": media.audio is not None,
            }
            for media in project.media.values()
        ],
        "recordings": [
            {"id": item.id, "name": item.name, "files": len(item.members)}
            for item in project.recordings.values()
        ],
        "sheets": [
            {
                "id": sheet.id,
                "name": sheet.name,
                "rate": sheet.rate,
                "clips": len(sheet.main),
                "out_frames": sum(clip.out_frames for clip in _enabled(project, sheet)),
                "not_renderable": report.blockers.get(sheet.id, []),
            }
            for sheet in project.sheets.values()
        ],
        "warnings": report.warnings,
    }
    if asked.sheet is None and len(project.sheets) != 1:
        return answer
    sheet = only(project.sheets, asked.sheet, "sheet")
    return answer | _page(project, sheet, asked.cursor, asked.limit)


def _enabled(project: Project, sheet: Sheet):
    return [clip for clip in (project.clips[name] for name in sheet.main) if clip.enabled]


def _page(project: Project, sheet: Sheet, cursor: int, limit: int) -> dict:
    clips, start = [], 0
    for number, name in enumerate(sheet.main):
        clip = project.clips[name]
        if cursor <= number < cursor + limit:
            end = clip.src_in + clip.out_frames * time.frame_ticks(sheet.rate)
            clips.append(
                {
                    "id": clip.id,
                    "recording": clip.recording_id,
                    "enabled": clip.enabled,
                    "out_start": start,
                    "out_frames": clip.out_frames,
                    "src_in": clip.src_in,
                    "src": f"{time.format_clock(clip.src_in)} - {time.format_clock(end)}",
                }
            )
        start += clip.out_frames if clip.enabled else 0
    following = cursor + limit
    return {
        "sheet": sheet.id,
        "clips": clips,
        "next": following if following < len(sheet.main) else None,
    }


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


def _read[T: BaseModel](model: type[T], values: dict, problems: list[dict]) -> T | None:
    try:
        return model.model_validate(values)
    except ValidationError as error:
        problems += [
            {"argument": ".".join(map(str, item["loc"])), "problem": item["msg"]}
            for item in error.errors()
        ]
        return None


class Service:
    def __init__(self, modules: Iterable[Module]) -> None:
        own = Module(
            "project",
            (
                Tool("project.create", "Start a project in a folder", "folder", Create, _create),
                Tool("project.show", "The project in short and its clips", "read", Show, _show),
                Tool(
                    *("sheet.undo", "Take back the last edit or batch", "folder", Undo),
                    lambda folder, call, asked: folder.undo(call, asked.named),
                    changes=True,
                ),
                Tool(
                    *("sheet.redo", "Make again what was taken back", "folder", Nothing),
                    lambda folder, call, _asked: folder.redo(call),
                    changes=True,
                ),
                Tool(
                    *("tools.list", "Every tool with its arguments", "system", Nothing),
                    lambda _asked: {"tools": self.menu()},
                ),
            ),
        )
        self._tools: dict[str, Tool] = {}
        for module in (own, *modules):
            for tool in module.tools:
                if tool.name in self._tools:
                    raise ValueError(f"two tools are called {tool.name}")
                self._tools[tool.name] = tool

    def menu(self) -> list[dict]:
        """What an adapter needs to offer the tools: it knows none of them by name."""
        return [
            {
                "name": tool.name,
                "summary": tool.summary,
                "needs_project": tool.kind != "system",
                "changes_project": tool.changes,
                "arguments": tool.arguments.model_json_schema(),
                "options": Options.model_json_schema() if tool.changes else {},
            }
            for tool in self._tools.values()
        ]

    def call(
        self,
        name: str,
        arguments: dict,
        *,
        channel: str,
        folder: Path | None = None,
        options: dict | None = None,
    ) -> dict:
        """`channel` is the adapter's own name. No argument of a caller can set it."""
        tool = self._tools.get(name)
        if tool is None:
            raise CadrikaError("no_tool", f"no tool {name}", hint="see tools.list")
        if options and not tool.changes:
            raise CadrikaError("bad_arguments", f"{name} changes nothing and takes no options")
        problems: list[dict] = []
        asked = _read(tool.arguments, arguments, problems)
        chosen = _read(Options, options or {}, problems)
        if problems:
            text = "; ".join(f"{item['argument']}: {item['problem']}" for item in problems)
            raise CadrikaError("bad_arguments", text, details=problems)
        if tool.kind == "system":
            return tool.run(asked)
        if folder is None:
            raise CadrikaError("no_project", f"{name} needs the folder of a project")
        project = ProjectFolder(folder)
        call = Call(
            tool=name,
            intent=asked.model_dump(mode="json"),
            author={"kind": "agent", "name": chosen.agent}
            if chosen.agent
            else {"kind": "human", "name": "owner"},
            channel=channel,
            batch=chosen.batch,
            key=chosen.key,
            expected_revision=chosen.expected_revision,
            dry_run=chosen.dry_run,
        )
        if tool.kind == "folder":
            return tool.run(project, call, asked)
        if tool.kind == "read":
            return tool.run(project.load(), asked)
        if tool.kind == "write":
            return project.commit(lambda draft: tool.run(draft, asked), call)
        return tool.run(_Job(project, call), asked)
