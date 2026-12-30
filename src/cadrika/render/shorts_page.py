"""One page for all the shorts of a project: whoever chooses takes a tick away from what is not
needed and gets one line that approves the rest."""

import html
import json
import os
import shlex
from importlib import resources
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from pydantic import Field

from cadrika.core import approvals, captions, time
from cadrika.core.errors import CadrikaError
from cadrika.core.sheets import only
from cadrika.core.tools import Arguments, JobContext, Module, Tool
from cadrika.platform.files import write_atomic
from cadrika.platform.paths import program
from cadrika.render import faces
from cadrika.render.faces import Sources
from cadrika.render.sheets import films

ENGLISH = {
    "title": "Which of these are published?",
    "take": "take it",
    "second": "s",
    "face": "Look here: {}",
    "end": "Listen to the end: is the thought over?",
    "approve": "To approve what is ticked, enter this in a terminal",
    "none": "Nothing is ticked.",
    "copy": "Copy",
}
STYLE = """
:root{color-scheme:light dark}
body{font:16px/1.45 system-ui;margin:0 auto;max-width:1500px;padding:20px 20px 150px;
 background:light-dark(#fff,#16191d);color:light-dark(#1c2126,#e4e8ec)}
h1{font-size:22px;margin:0 0 16px}
main{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:24px 20px}
video{width:100%;aspect-ratio:9/16;background:#000;border-radius:10px;display:block}
h2{font-size:17px;margin:10px 0 2px}
p{margin:0 0 8px;color:light-dark(#59636d,#9aa5b0);font-size:15px}
p.face{color:light-dark(#a02020,#ff9b8f)}
label{display:inline-flex;gap:8px;align-items:center;cursor:pointer;padding:4px 0}
input{width:20px;height:20px}
article:has(input:not(:checked)) video{opacity:.4}
footer{position:fixed;inset:auto 0 0;padding:12px 20px;border-top:1px solid
 light-dark(#dfe3e7,#2c3238);background:light-dark(#fff,#16191d)}
footer div{display:flex;gap:10px;margin-top:6px}
code{flex:1;padding:10px;overflow-x:auto;white-space:pre;border-radius:6px;
 background:light-dark(#f3f5f7,#22282e)}
button{font:inherit;padding:4px 16px;cursor:pointer}
:focus-visible{outline:3px solid #2f7dc1}
"""
SCRIPT = """
const ticks=[...document.querySelectorAll("input")],line=document.querySelector("code");
const films=[...document.querySelectorAll("video")],copy=document.querySelector("button");
const show=()=>{const seen=ticks.filter(t=>t.checked).map(t=>t.value).join(",");
 line.textContent=seen?line.dataset.line+seen:line.dataset.none;copy.disabled=!seen};
for(const tick of ticks){tick.checked=true;tick.onchange=show}
for(const film of films)film.onplay=()=>films.forEach(other=>other!==film&&other.pause());
copy.onclick=()=>{const range=document.createRange();range.selectNodeContents(line);
 getSelection().removeAllRanges();getSelection().addRange(range);
 navigator.clipboard?.writeText(line.textContent)};
show();
"""


class Page(Arguments):
    sheets: list[str] = Field(default_factory=list)
    """the shorts to show; without it, all of them"""
    language: Literal["en", "ru"] = "en"
    """of the labels on the page"""


def labels(language: str) -> dict[str, str]:
    if language == "en":
        return ENGLISH
    file = resources.files("cadrika.render").joinpath(f"shorts_{language}.json")
    return json.loads(file.read_text("utf-8"))


def module(sources: Sources) -> Module:
    def write(context: JobContext, arguments: Page) -> dict:
        project = context.project()
        names = arguments.sheets or [item.sheet_id for item in project.shorts.values()]
        if not names:
            raise CadrikaError("no_shorts", "there are no shorts", hint="shorts.add")
        label, cards, told = labels(arguments.language), [], []
        folder = context.folder / "review" / f"r{project.revision}-shorts"
        chosen = [only(project.sheets, name, "sheet") for name in names]
        drafts = {}
        for sheet in chosen:
            short = approvals.short_of(project, sheet)
            if short is None:
                raise CadrikaError("not_a_short", f"{sheet.id} is not a short")
            full = approvals.digest(project, sheet)
            drafts[sheet.id] = short, full, films(context.folder, sheet, full, "draft")
        if missing := [name for name, (_short, _full, found) in drafts.items() if not found]:
            raise CadrikaError(
                "no_draft",
                "some shorts have no draft of what they are now",
                hint="render.start",
                details=[{"sheet": name} for name in missing],
            )
        for sheet in chosen:
            short, full, found = drafts[sheet.id]
            frames = sum(project.clips[name].out_frames for name in sheet.main)
            length = round(frames * time.frame_ticks(sheet.rate) / time.TICKS)
            on_faces = faces.check(project, sheet, sources, context)
            film = quote(Path(os.path.relpath(found[-1], folder)).as_posix())
            hook = html.escape(" ".join(captions.plain(line) for line in short.hook))
            seen = f"{sheet.id}:{full[: approvals.SHORT]}"
            where = ", ".join(item["film"].split(".")[0] for item in on_faces)
            wrong = f'<p class="face">{label["face"].format(where)}</p>' if where else ""
            if captions.unfinished(short):
                wrong += f'<p class="face">{label["end"]}</p>'
            cards.append(
                f'<article><video src="{film}" controls preload="metadata"></video>'
                f"<h2>{hook}</h2><p>{length} {label['second']} \u00b7 "
                f"{html.escape(short.reason)}</p>{wrong}"
                f'<label><input type="checkbox" value="{seen}" checked> {label["take"]}</label>'
                "</article>"
            )
            told.append({"sheet": sheet.id, "name": sheet.name, "seconds": length})
            told[-1] |= {"faces": on_faces} if on_faces else {}
        project_folder = shlex.quote(str(context.folder.resolve()))
        line = f"{shlex.quote(program())} shorts.approve --project {project_folder} --seen "
        text = (
            f'<!doctype html><html lang="{arguments.language}"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width">'
            f"<title>{html.escape(project.name)}</title><style>{STYLE}</style>\n"
            f"<h1>{label['title']}</h1><main>\n{chr(10).join(cards)}\n</main>\n"
            f"<footer>{label['approve']}<div><code data-line='{html.escape(line)}' "
            f"data-none='{html.escape(label['none'])}'></code>"
            f"<button>{label['copy']}</button></div></footer>\n<script>{SCRIPT}</script>\n"
        )
        folder.mkdir(parents=True, exist_ok=True)
        write_atomic(folder / "shorts.html", text.encode())
        return {"page": str(folder / "shorts.html"), "shorts": told}

    return Module(
        "shorts_page",
        (Tool("review.shorts", "One page to choose and approve shorts by", "job", Page, write),),
    )
