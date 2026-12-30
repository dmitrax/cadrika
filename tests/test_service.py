"""The menu is a contract: agents and scripts are written against it."""

import pytest
import video_lab

from cadrika import app
from cadrika.core.errors import CadrikaError
from cadrika.core.tools import Arguments, Module, Tool
from cadrika.service import Service
from cadrika.store.folder import ProjectFolder

# Every tool: what it takes, `!` for what it cannot do without, and whether it changes a
# project. A tool or an argument that goes away or is renamed breaks somebody, so this list is
# changed by hand and on purpose.
MENU = {
    "project.create": ("name!", False),
    "project.show": ("sheet cursor limit", False),
    "sheet.undo": ("named", True),
    "sheet.redo": ("", True),
    "tools.list": ("", False),
    "job.get": ("job!", False),
    "job.cancel": ("job!", False),
    "ffmpeg.install": ("source", False),
    "system.check": ("", False),
    "media.add": ("path!", True),
    "media.locate": ("path!", False),
    "media.look": ("at! recording", False),
    "words.read": ("first film joins characters recording sheet", False),
    "sheet.append": ("src_in src_out recording sheet", True),
    "sheet.cut": ("src_in! src_out! reason! recording sheet", True),
    "cuts.propose": ("cuts! recording sheet", True),
    "cuts.list": ("state sheet doubtful cursor limit", False),
    "cuts.reject": ("cuts!", True),
    "cuts.restore": ("cuts!", True),
    "cuts.preview": ("sheet", False),
    "cuts.apply": ("seen! sheet", True),
    "cuts.find_pauses": (
        *("quieter_than longer_than keep_after keep_before recording sheet", True),
    ),
    "cuts.propose_words": ("transcript! words! quieter_than recording sheet", True),
    "cuts.find_fillers": ("quieter_than recording sheet", True),
    "protect.add": ("src_in! src_out! reason! recording", True),
    "sheet.times": ("at! recording sheet", False),
    "sheet.canvas": ("width! height! sheet", True),
    "mask.add": ("src_in! src_out! x! y! width! height! reason! kind color recording", True),
    "mask.remove": ("mask!", True),
    "scene.add": (
        "src_in! src_out windows! background behind color dim fade_frames art recording sheet",
        True,
    ),
    "scene.remove": ("scene!", True),
    "scene.retouch": ("window! strength! sheet", True),
    "chapters.set": ("chapters! recording sheet", True),
    "chapters.text": ("sheet", False),
    "review.frames": ("src_in src_out changes_over sheet", False),
    "review.page": ("language sheet", False),
    "review.faces": ("sheet", False),
    "review.shorts": ("sheets language", False),
    "faces.install": ("source", False),
    "shorts.add": ("transcript! shorts! sheet", True),
    "shorts.write": ("shorts!", True),
    "shorts.style": (
        "accent color hook_size captions_size shade top bottom side "
        "sheets hook_font hook_letters captions_font captions_letters",
        True,
    ),
    "shorts.show": ("", False),
    "frame.show": (
        "accent color hook_size captions_size shade top bottom side sheet! at! retouch small",
        False,
    ),
    "shorts.approve": ("seen!", True),
    "captions.text": ("sheet", False),
    "speech.install": ("source", False),
    "speech.transcribe": ("media", True),
    "sheet.approve": ("seen! sheet", True),
    "render.start": ("sheet", False),
    "render.final": ("sheet height", False),
    "render.light": ("sheet", False),
    "cache.show": ("", False),
    "cache.clear": ("what yes", False),
}
OPTIONS = {"dry_run", "expected_revision", "key", "batch", "agent"}


def test_the_menu_is_what_it_was():
    found = {}
    for tool in app.build().menu():
        schema = tool["arguments"]
        needed = schema.get("required", [])
        names = [name + "!" * (name in needed) for name in schema["properties"]]
        found[tool["name"]] = (" ".join(names), tool["changes_project"])
        assert set(tool["options"].get("properties", {})) == (
            OPTIONS if tool["changes_project"] else set()
        )
        assert tool["summary"]
    assert found == MENU


def test_two_tools_of_one_name_are_refused():
    twin = Module("a", (Tool("x.y", "x", "system", Arguments, lambda _asked: {}),))
    with pytest.raises(ValueError, match=r"two tools are called x\.y"):
        Service([twin, twin])


@pytest.fixture
def one(cadrika, films):
    cadrika("project.create", name="demo")
    cadrika("media.add", path=films())
    cadrika("sheet.append", src_in=1, src_out=5)
    return cadrika


def test_every_mistake_is_told_at_once(cadrika):
    error = cadrika(
        "sheet.cut", src_in="soon", src_out="1:2:3:4", expected_revision="last", dry_run=True
    )["error"]
    assert error["code"] == "bad_arguments"
    assert [item["argument"] for item in error["details"]] == [
        *("src_in", "src_out", "reason", "expected_revision")
    ]
    assert error["applied"] is False


def without_ids(value, names):
    """New ids are random: compare everything else."""
    if isinstance(value, dict):
        return {key: without_ids(item, names) for key, item in value.items()}
    if isinstance(value, list):
        return [without_ids(item, names) for item in value]
    if isinstance(value, str):
        section, _, name = value.rpartition("/")
        return value if name in names else f"{section}/new {name.split('_')[0]}"
    return value


def test_a_dry_run_tells_what_the_edit_does(one, tmp_path):
    folder = ProjectFolder(tmp_path / "project")
    before = folder.file.read_bytes(), folder.journal.path.read_bytes()
    known = {*folder.load().clips, *folder.load().sheets, *folder.load().recordings}
    arguments = {"src_in": 2, "src_out": "3.01", "reason": "a pause"}
    dry = one("sheet.cut", **arguments, dry_run=True)
    assert (folder.file.read_bytes(), folder.journal.path.read_bytes()) == before
    real = one("sheet.cut", **arguments)
    assert (dry.pop("dry_run"), dry.pop("changed"), real.pop("changed")) == (True, False, True)
    assert dry.pop("revision") + 1 == real.pop("revision")
    known |= {"manual", "applied", "a pause", "cut_all"}
    assert without_ids(dry, known) == without_ids(real, known)
    assert real["touched"] == {
        "added": {"clips": 1, "cuts": 1},
        "changed": {"clips": 1},
        "reordered": {"sheets": 1},
    }


def test_a_cut_through_the_command_line(one):
    answer = one("sheet.cut", src_in=2, src_out="3.01", reason="a pause")
    # 3.01 s is between the frames 90 and 91: what was asked and what was made are both kept.
    assert answer["removed_frames"] == 30
    assert answer["cut"]["src_asked_out"] == 722400
    assert answer["cut"]["src_out"] == 720000
    shown = one("project.show")
    assert [(clip["out_start"], clip["out_frames"]) for clip in shown["clips"]] == [
        *((0, 30), (30, 60))
    ]
    kept = [*range(30, 60), *range(90, 150)]
    assert video_lab.numbers(one("render.start")["file"]) == kept
    one("sheet.undo")
    assert video_lab.numbers(one("render.start")["file"]) == list(range(30, 150))
    one("sheet.redo")
    assert video_lab.numbers(one("render.start")["file"]) == kept


@pytest.mark.parametrize(
    ("src_in", "src_out", "pieces"),
    [
        (0, 2, [(60, 90)]),
        (4, 6, [(30, 90)]),
        (0, 6, []),
        (2, 3, [(30, 30), (90, 60)]),
        (1, 5, []),
        ("2.9", "2.99", [(30, 57), (90, 60)]),
    ],
)
def test_a_cut_takes_out_only_its_range(one, src_in, src_out, pieces):
    one("sheet.cut", src_in=src_in, src_out=src_out, reason="x")
    clips = one("project.show")["clips"]
    assert [(clip["src_in"] // 8000, clip["out_frames"]) for clip in clips] == pieces


def test_a_cut_of_nothing_is_an_error(one):
    assert (
        one("sheet.cut", src_in="5.5", src_out="5.9", reason="x")["error"]["code"]
        == "nothing_to_cut"
    )
    assert one("sheet.cut", src_in=3, src_out="3.001", reason="x")["error"]["code"] == "empty_range"


def test_a_piece_keeps_where_it_came_from(one, tmp_path):
    for second in (2, 3):
        one("sheet.cut", src_in=second, src_out=f"{second}.5", reason="x")
    project = ProjectFolder(tmp_path / "project").load()
    first, *others = next(iter(project.sheets.values())).main
    assert project.clips[first].origin_id is None
    assert [project.clips[name].origin_id for name in others] == [first, first]


def test_a_long_sheet_is_read_in_pages(one):
    for number in range(4):
        one("sheet.append", src_in=number, src_out=f"{number}.5")
    pages, cursor = [], 0
    while cursor is not None:
        page = one("project.show", cursor=cursor, limit=2)
        pages.append(page["clips"])
        cursor = page["next"]
    assert [len(page) for page in pages] == [2, 2, 1]
    whole = one("project.show")
    assert [clip for page in pages for clip in page] == whole["clips"]
    assert whole["sheets"][0]["out_frames"] == 120 + 4 * 15


def test_options_reach_the_journal(one, tmp_path):
    first = one("sheet.append", src_in=0, src_out=1, key="k", batch="b", agent="helper")
    assert one("sheet.append", src_in=0, src_out=1, key="k")["repeated"] is True
    entry = ProjectFolder(tmp_path / "project")
    entry.load()
    line = entry.journal.entries[-1]
    assert line["revisions"][1] == first["revision"]
    assert (line["author"], line["channel"], line["batch"]) == (
        *({"kind": "agent", "name": "helper"}, "cli", "b"),
    )
    assert line["intent"]["src_out"] == "1"
    refused = one("sheet.append", src_in=0, src_out=1, expected_revision=1)["error"]
    assert (refused["code"], refused["retryable"]) == ("revision_changed", True)


def test_the_channel_is_not_an_argument(one):
    with pytest.raises(SystemExit):
        one("sheet.undo", channel="owner")
    service = app.build()
    with pytest.raises(CadrikaError) as caught:
        service.call("sheet.undo", {}, channel="mcp", options={"channel": "cli"})
    assert caught.value.details[0]["argument"] == "channel"


def test_our_own_mistake_is_an_answer_too(one, monkeypatch, capsys):
    monkeypatch.setattr(ProjectFolder, "load", lambda _folder: 1 / 0)
    error = one("project.show")["error"]
    assert (error["code"], error["applied"]) == ("internal", None)
