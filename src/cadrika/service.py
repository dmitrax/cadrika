"""The one layer every adapter talks to: a menu of tools, and one way to call them."""

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from time import sleep

from pydantic import BaseModel, Field, ValidationError

from cadrika.core import approvals, checks, time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Author, Mask, Project, Scene, Sheet, new_id
from cadrika.core.sheets import only
from cadrika.core.tools import Arguments, Module, Tool
from cadrika.jobs import queue
from cadrika.jobs.worker import Handle, do_one, stop_politely, work
from cadrika.store.folder import Call, ProjectFolder

__all__ = ["CadrikaError", "Desk", "Options", "Service", "stop_politely"]


@dataclass(frozen=True)
class Desk:
    """What a window needs of the machine it is on."""

    open_window: Callable[[str], None]
    """shows an address to the person at this machine"""
    theme: Path
    """a folder with a look of its own; it may be missing"""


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


class Named(Arguments):
    job: str


class Approve(Arguments):
    seen: str
    """the code from the answer of the draft that was looked at"""
    sheet: str | None = None
    """may be left out when there is only one"""


class ApproveShorts(Arguments):
    seen: list[str] = Field(min_length=1)
    """the shorts and what was seen of them, as sheet:code, from the page of review.shorts"""


class Undo(Arguments):
    named: str | None = None
    """take back this batch, even from under later edits when they do not touch it"""


def _create(folder: ProjectFolder, _call: Call, asked: Create) -> dict:
    sheet = Sheet(id=new_id("sheet"), name="main")
    project = Project(id=new_id("project"), name=asked.name, sheets={sheet.id: sheet})
    folder.create(project)
    return {"revision": 0, "changed": True, "project": project.id, "sheet": sheet.id}


def _approve(folder: ProjectFolder, call: Call, asked: Approve) -> dict:
    by = Author(kind=call.author["kind"], name=call.author["name"])
    at = datetime.now(UTC).isoformat(timespec="milliseconds")

    def edit(project: Project) -> dict:
        sheet = only(project.sheets, asked.sheet, "sheet")
        return approvals.approve(project, sheet, asked.seen, by, call.channel, at)

    return folder.commit(edit, call)


def _approve_shorts(folder: ProjectFolder, call: Call, asked: ApproveShorts) -> dict:
    by = Author(kind=call.author["kind"], name=call.author["name"])
    at = datetime.now(UTC).isoformat(timespec="milliseconds")

    def edit(project: Project) -> dict:
        for item in asked.seen:
            name, _, code = item.partition(":")
            sheet = only(project.sheets, name, "sheet")
            approvals.approve(project, sheet, code, by, call.channel, at)
        return {"approved": [item.partition(":")[0] for item in asked.seen]}

    return folder.commit(edit, call)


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
                "approved": approvals.holds(project, sheet) is not None,
            }
            for sheet in project.sheets.values()
        ],
        "masks": [
            {**_when(item), "box": item.box.model_dump(), "kind": item.kind, "reason": item.reason}
            for item in project.masks.values()
        ],
        "scenes": [
            {**_when(item), "windows": len(item.windows), "background": item.background}
            for item in project.scenes.values()
        ],
        "warnings": report.warnings,
    }
    if asked.sheet is None and len(project.sheets) != 1:
        return answer
    sheet = only(project.sheets, asked.sheet, "sheet")
    return answer | _page(project, sheet, asked.cursor, asked.limit)


def _when(item: Mask | Scene) -> dict:
    src = f"{time.format_clock(item.src_in)} - {time.format_clock(item.src_out)}"
    return {"id": item.id, "src": src}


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


class _Context:
    """`JobContext` for the tools: the project from the store, the rest from the queue."""

    def __init__(self, folder: ProjectFolder, call: Call, handle: Handle) -> None:
        self.folder = folder.path
        self._folder = folder
        self._call = call
        self.progress = handle.progress
        self.cancelled = handle.cancelled
        self.started = handle.started

    def project(self) -> Project:
        return self._folder.load()

    def commit(self, edit: Callable[[Project], dict]) -> dict:
        return self._folder.commit(edit, self._call)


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
                    *("sheet.approve", "A person says yes to the sheet as it is", "folder"),
                    *(Approve, _approve),
                    changes=True,
                ),
                Tool(
                    *("shorts.approve", "A person says yes to several shorts at once", "folder"),
                    *(ApproveShorts, _approve_shorts),
                    changes=True,
                ),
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
                    *("job.get", "How far a job is, and its answer", "system", Named),
                    lambda asked: {"job": queue.get(asked.job).as_dict()},
                ),
                Tool(
                    *("job.cancel", "Stop a job", "system", Named),
                    lambda asked: {"job": queue.cancel(asked.job).as_dict()},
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
                "is_job": tool.kind == "job",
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
        if tool.kind == "files":
            return tool.run(project.load(), project, asked)
        if tool.kind == "write":
            return project.commit(lambda draft: tool.run(draft, asked), call)
        return self._start(project, tool, call, asked)

    # --- long work ---------------------------------------------------------------------------

    def _start(self, folder: ProjectFolder, tool: Tool, call: Call, asked: Arguments) -> dict:
        folder.load()  # A job for no project is refused now, not later.
        request = {
            "arguments": asked.model_dump(mode="json"),
            "call": {
                name: getattr(call, name)
                for name in ("author", "channel", "batch", "key", "expected_revision", "dry_run")
            },
        }
        job = queue.start(tool.name, str(folder.path.resolve()), request, call.key)
        return {"job": job.id, "state": job.state}

    def _run(self, job: queue.Job, handle: Handle) -> dict:
        tool = self._tools[job.tool]
        asked = tool.arguments.model_validate(job.request["arguments"])
        call = Call(tool=job.tool, intent=job.request["arguments"], **job.request["call"])
        if call.key is None and not call.dry_run:
            # Taken over after a crash, the job must not make its edit twice.
            call = replace(call, key=job.id)
        return tool.run(_Context(ProjectFolder(Path(job.folder)), call, handle), asked)

    def finish(self, name: str) -> dict:
        """Do this job here and now, or wait for the worker that has it."""
        while (job := queue.get(name)).state not in queue.FINISHED:
            try:
                if do_one(self._run, name) is None:
                    sleep(0.2)
            except KeyboardInterrupt:
                queue.cancel(name)
                raise
        if job.error or job.state != "done":
            error = job.error or CadrikaError("cancelled", "stopped on request").as_dict()
            raise CadrikaError(error.pop("code"), error.pop("message"), **error)
        return {"job": job.id, **job.answer}

    def work(self, *, until_empty: bool) -> Iterator[dict]:
        """Do the jobs of this machine. Each one is told when it ends."""
        stop_politely()
        for job in work(self._run, until_empty=until_empty):
            yield job.as_dict()
