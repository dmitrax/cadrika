"""One page for the person who says yes: the draft, the places to listen to, what was taken
out by its meaning, and the chapters. It shows and changes nothing."""

import html
import json
import os
import shlex
from collections import Counter
from importlib import resources
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from cadrika.core import approvals, chapters, time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Cut, Project, Sheet, recording_length
from cadrika.core.sheets import in_film, only
from cadrika.core.tools import Arguments, JobContext, Module, Tool
from cadrika.core.words import Words, load
from cadrika.platform.files import write_atomic
from cadrika.platform.paths import program
from cadrika.render.sheets import films

# A longer list is not listened to.
MOST = 10
# Seconds played before a join, to hear how it is come to.
RUN_UP = 3

ENGLISH = {
    "listen": "Listen to these joins",
    "more": "Not shown: {}",
    "meant": "Taken out by meaning",
    "chapters": "Chapters",
    "approve": "To approve, enter this in a terminal",
    "pauses": "pauses taken out: {}",
    "fillers": "fillers: {}",
    "second": "s",
}
STYLE = """
:root{color-scheme:light dark}
body{font:16px/1.45 system-ui;margin:0 auto;max-width:1100px;padding:16px;
 background:light-dark(#fff,#16191d);color:light-dark(#1c2126,#e4e8ec)}
video{width:100%;max-height:62vh;background:#000;position:sticky;top:0}
h2{font-size:18px;margin:24px 0 8px}
ol,ul{list-style:none;margin:0;padding:0}
li{display:flex;gap:12px;align-items:baseline;padding:6px 0;
 border-top:1px solid light-dark(#dfe3e7,#2c3238)}
button{font:inherit;font-variant-numeric:tabular-nums;padding:4px 10px;cursor:pointer;
 border:1px solid light-dark(#aab3bb,#56616b);border-radius:6px;
 background:light-dark(#f3f5f7,#22282e);color:inherit}
button:focus-visible{outline:3px solid #2f7dc1}
small{color:light-dark(#59636d,#9aa5b0)}
code{display:block;padding:10px;overflow-x:auto;white-space:pre;
 background:light-dark(#f3f5f7,#22282e);border-radius:6px}
"""
SCRIPT = """
const film=document.querySelector("video");
for(const button of document.querySelectorAll("button[data-at]"))
 button.onclick=()=>{film.currentTime=Math.max(0,button.dataset.at);film.play()};
"""


class Page(Arguments):
    language: Literal["en", "ru"] = "en"
    """of the labels on the page"""
    sheet: str | None = None
    """may be left out when there is only one"""


def labels(language: str) -> dict[str, str]:
    if language == "en":
        return ENGLISH
    file = resources.files("cadrika.render").joinpath(f"page_{language}.json")
    return json.loads(file.read_text("utf-8"))


def _said(cut: Cut, known: dict[str, Words]) -> str:
    if cut.words is None:
        return ""
    words = known[cut.words.transcript_id].words[cut.words.first : cut.words.last + 1]
    return " ".join(word.text for word in words)


def _rows(project: Project, sheet: Sheet, folder: Path) -> tuple[list[dict], list[dict]]:
    """The joins that may be heard, and the cuts somebody meant, in the order of the film."""
    cuts = [
        cut
        for cut in project.cuts.values()
        if (cut.sheet_id, cut.kind, cut.state) == (sheet.id, "cut_all", "applied")
        and (cut.doubt or cut.edge == "manual")
    ]
    names = {cut.words.transcript_id for cut in cuts if cut.words}
    known = {name: load(folder, project.transcripts[name]) for name in names}
    frame = time.frame_ticks(sheet.rate)
    whole = frame * sum(
        clip.out_frames for name in sheet.main if (clip := project.clips[name]).enabled
    )
    rows = []
    for cut in cuts:
        [(film, _cut)] = in_film(project, sheet, cut.recording_id, [cut.src_out])
        rows.append(
            {
                "at": whole if film is None else film,
                "src": time.format_clock(cut.src_in),
                "seconds": round((cut.src_out - cut.src_in) / time.TICKS, 1),
                "said": _said(cut, known),
                "reason": cut.reason,
                "doubt": cut.doubt,
            }
        )
    rows.sort(key=lambda row: row["at"])
    return [row for row in rows if row["doubt"]], [row for row in rows if not row["doubt"]]


def _summary(project: Project, sheet: Sheet, label: dict[str, str]) -> str:
    """How long it was and is, and how much of it went without a word being meant."""
    used = {project.clips[name].recording_id for name in sheet.main}
    before = sum(recording_length(project, project.recordings[name]) for name in used)
    after = time.frame_ticks(sheet.rate) * sum(
        clip.out_frames for name in sheet.main if (clip := project.clips[name]).enabled
    )
    edges = Counter(
        cut.edge
        for cut in project.cuts.values()
        if (cut.sheet_id, cut.kind, cut.state) == (sheet.id, "cut_all", "applied")
    )
    was, now = (time.format_clock(ticks).split(".")[0] for ticks in (before, after))
    pauses, fillers = (
        label[name].format(edges[edge]) for name, edge in (("pauses", "pause"), ("fillers", "word"))
    )
    return f"{was} \u2192 {now} \u00b7 {pauses} \u00b7 {fillers}"


def _button(ticks: int, run_up: int = 0) -> str:
    clock = time.format_clock(ticks).split(".")[0]
    return f'<button data-at="{ticks / time.TICKS - run_up:.3f}">{clock}</button>'


def _cuts(title: str, rows: list[dict], second: str, note: str = "") -> str:
    if not rows:
        return ""
    lines = []
    for row in rows:
        why = f"{row['reason']} \u00b7 {row['seconds']} {second}"
        lines.append(
            f"<li>{_button(row['at'], RUN_UP)}<span>{html.escape(row['said'])} "
            f"<small>{html.escape(why)}</small></span></li>"
        )
    return f"<h2>{title}</h2>{note}<ul>\n{chr(10).join(lines)}\n</ul>"


def _titles(title: str, shown: list[dict]) -> str:
    if not shown:
        return ""
    lines = [
        f"<li>{_button(time.parse_clock(item['film']))}<span>{html.escape(item['title'])}</span>"
        for item in shown
    ]
    return f"<h2>{title}</h2><ol>\n{chr(10).join(lines)}\n</ol>"


def write(context: JobContext, arguments: Page) -> dict:
    project = context.project()
    sheet = only(project.sheets, arguments.sheet, "sheet")
    full = approvals.digest(project, sheet)
    drafts = films(context.folder, sheet, full, "draft")
    if not drafts:
        raise CadrikaError(
            "no_draft", "there is no draft of the sheet as it is now", hint="render.start"
        )
    code = full[: approvals.SHORT]
    label = labels(arguments.language)
    doubtful, meant = _rows(project, sheet, context.folder)
    shown = chapters.told(project, sheet)
    where = shlex.quote(str(context.folder.resolve()))
    line = (
        f"{shlex.quote(program())} sheet.approve --project {where} --sheet {sheet.id} --seen {code}"
    )
    more = len(doubtful) - MOST
    folder = context.folder / "review" / f"r{project.revision}-{code}"
    film = quote(Path(os.path.relpath(drafts[-1], folder)).as_posix())
    body = "\n".join(
        [
            f'<video src="{film}" controls preload="metadata"></video>',
            f"<p>{html.escape(_summary(project, sheet, label))}</p>",
            _cuts(
                label["listen"],
                doubtful[:MOST],
                label["second"],
                f"<p>{label['more'].format(more)}</p>" if more > 0 else "",
            ),
            _cuts(label["meant"], meant, label["second"]),
            _titles(label["chapters"], shown),
            f"<h2>{label['approve']}</h2><code>{html.escape(line)}</code>",
        ]
    )
    text = (
        f'<!doctype html><html lang="{arguments.language}"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width">'
        f"<title>{html.escape(project.name)}</title><style>{STYLE}</style>\n"
        f"{body}\n<script>{SCRIPT}</script>\n"
    )
    folder.mkdir(parents=True, exist_ok=True)
    write_atomic(folder / "film.html", text.encode())
    return {
        "page": str(folder / "film.html"),
        "seen": code,
        "to_approve": line,
        "doubtful": len(doubtful),
        "not_shown": max(0, more),
        "meant": len(meant),
        "chapters": len(shown),
    }


MODULE = Module(
    "page",
    (Tool("review.page", "One page to watch and approve a film by", "job", Page, write),),
)
