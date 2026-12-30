"""The schema, its one check, and files of every version it has ever had."""

import ast
import json
from pathlib import Path

import pytest
from sample_project import AGENT, SUM, sample

from cadrika.core import checks, migrations, model
from cadrika.core.errors import CadrikaError
from cadrika.store.folder import dump, parse

DATA = Path(__file__).parent / "data"


# --- files ----------------------------------------------------------------------------------


def test_there_is_a_step_and_a_file_for_every_version():
    assert len(migrations.STEPS) + 1 == model.SCHEMA_VERSION
    assert [path.name for path in sorted(DATA.glob("project_v*.json"))] == [
        f"project_v{version}.json" for version in range(1, model.SCHEMA_VERSION + 1)
    ]


@pytest.mark.parametrize("path", sorted(DATA.glob("project_v*.json")), ids=lambda path: path.stem)
def test_a_file_of_any_version_opens(path):
    project = parse(path.read_bytes())
    assert checks.check(project).problems == []


def test_open_and_save_changes_nothing():
    data = (DATA / f"project_v{model.SCHEMA_VERSION}.json").read_bytes()
    assert dump(parse(data)) == data


def test_the_file_of_the_current_version_shows_the_whole_schema():
    """Every section is filled, and the sample of the tests is that very project."""
    project = sample()
    assert all(getattr(project, section) for section in model.SECTIONS)
    assert dump(project) == (DATA / f"project_v{model.SCHEMA_VERSION}.json").read_bytes()
    assert set(model.Project.model_fields) == {
        *("schema_version", "id", "name", "revision"),
        *model.SECTIONS,
    }


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"schema_version": model.SCHEMA_VERSION + 1}, "newer_project"),
        ({"schema_version": 0}, "not_a_project"),
        ({"schema_version": "1"}, "not_a_project"),
        ({"schema_version": True}, "not_a_project"),
        ({"schema_version": 1.0}, "not_a_project"),
        ({"schema_version": None}, "not_a_project"),
        ({"unknown": 1}, "wrong_project"),
        ({"revision": "7"}, "wrong_project"),
        ({"revision": 7.0}, "wrong_project"),
        ({"revision": True}, "wrong_project"),
    ],
)
def test_a_wrong_file_is_refused(change, code):
    raw = json.loads(dump(sample())) | change
    with pytest.raises(CadrikaError) as caught:
        parse(json.dumps(raw).encode())
    assert caught.value.code == code


@pytest.mark.parametrize("data", [b"", b"{", b"[]", b"1", b"\xff\xfe"])
def test_not_a_project_at_all(data):
    with pytest.raises(CadrikaError) as caught:
        parse(data)
    assert caught.value.code == "not_a_project"


# --- the chain of steps ----------------------------------------------------------------------


def test_each_step_runs_once_and_in_order():
    def step(name):
        return lambda raw: raw | {"steps": [*raw["steps"], name]}

    steps = (step("1 to 2"), step("2 to 3"))
    assert migrations.upgrade({"schema_version": 1, "steps": []}, steps) == {
        "schema_version": 3,
        "steps": ["1 to 2", "2 to 3"],
    }
    assert migrations.upgrade({"schema_version": 2, "steps": []}, steps)["steps"] == ["2 to 3"]
    current = {"schema_version": 3, "steps": []}
    assert migrations.upgrade(current, steps) == current
    with pytest.raises(CadrikaError, match="has schema version 4, this program knows 3"):
        migrations.upgrade({"schema_version": 4}, steps)


def test_a_step_does_not_see_the_live_models():
    tree = ast.parse(Path(migrations.__file__).read_text(encoding="utf-8"))
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert imported == {"collections.abc", "cadrika.core.errors"}


# --- the check -------------------------------------------------------------------------------


def test_the_sample_is_right_but_says_more_than_can_be_rendered():
    report = checks.check(sample())
    assert report.problems == []
    assert report.warnings == []
    # The overlay is on; the disabled clip, the disabled track and the proposal do not count.
    assert [note["code"] for note in report.blockers["sheet_main"]] == ["only_main"]
    assert [note["code"] for note in report.blockers["sheet_short"]] == ["empty_sheet"]


def change(path, value):
    def apply(project):
        *parts, last = path.split(".")
        target = project
        for part in parts:
            if isinstance(target, dict):
                target = target[part]
            elif isinstance(target, list):
                target = target[int(part)]
            else:
                target = getattr(target, part)
        if isinstance(target, dict):
            target[last] = value(target) if callable(value) else value
        elif isinstance(target, list):
            target[int(last)] = value
        else:
            setattr(target, last, value)

    return apply


HUGE = 10**12


@pytest.mark.parametrize(
    ("edit", "code"),
    [
        (change("clips.other", lambda clips: clips["clip_a"]), "wrong_key"),
        (change("participants.person_1.id", "clip_a"), "same_id"),
        (change("clips.clip_a.recording_id", "nowhere"), "no_entity"),
        (change("recordings.rec_solo.members.0.media_id", "nowhere"), "no_entity"),
        (change("sheets.sheet_main.main", ["clip_a", "clip_b", "gone"]), "no_entity"),
        (change("sheets.sheet_main.main", ["clip_a"]), "clip_place"),
        (change("sheets.sheet_main.main", ["clip_a", "clip_b", "clip_a"]), "clip_place"),
        (change("sheets.sheet_short.main", ["clip_a"]), "clip_place"),
        (change("sheets.sheet_main.rate", None), "no_rate"),
        (change("clips.clip_a.out_frames", 60 * 30), "past_end"),
        (change("clips.clip_a.src_in", HUGE), "past_end"),
        (change("clips.clip_over.anchor", None), "wrong_anchor"),
        (change("clips.clip_a.anchor", model.ClipAnchor(clip_id="clip_b")), "wrong_anchor"),
        (change("cuts.cut_pause.src_out", 720720), "wrong_range"),
        (change("protected.keep_1.src_out", HUGE), "wrong_range"),
        (change("comments.comment_1.src_out", 1), "wrong_range"),
        (change("cuts.cut_mute.media_id", None), "wrong_cut"),
        (change("cuts.cut_pause.media_id", "media_screen"), "wrong_cut"),
        (change("cuts.cut_pause.words.last", 1), "wrong_range"),
        (change("cuts.cut_pause.words.transcript_id", "text_2"), "no_entity"),
        (change("recordings.rec_call.members.1.media_id", "media_screen"), "same_member"),
        (change("comments.comment_2.accepted_by", None), "not_a_person"),
        (change("comments.comment_2.accepted_by", model.Author(**AGENT)), "not_a_person"),
        (change("comments.comment_1.handed_until", None), "no_term"),
        (change("masks.mask_link.media_id", "media_guest"), "wrong_media"),
        (change("masks.mask_link.media_id", "nowhere"), "no_entity"),
        (change("masks.mask_link.box.x", 1621), "wrong_box"),
        (change("masks.mask_link.src_out", 80080), "wrong_range"),
        (change("scenes.scene_1.windows.0.source.height", 901), "wrong_box"),
        (change("scenes.scene_1.windows.0.place.y", 721), "wrong_box"),
        (change("scenes.scene_1.behind.y", 541), "wrong_box"),
        (change("scenes.scene_1.sheet_id", "nowhere"), "no_entity"),
        (
            change("scenes.x", lambda all_: all_["scene_1"].model_copy(update={"id": "x"})),
            "two_scenes",
        ),
        (change("chapters.chapter_1.src_at", HUGE), "past_end"),
        (change("chapters.chapter_1.sheet_id", "nowhere"), "no_entity"),
        (change("approvals.approval_1.by", model.Author(**AGENT)), "not_a_person"),
        (change("shorts.short_1.sheet_id", "nowhere"), "no_entity"),
        (change("shorts.short_1.transcript_id", "nowhere"), "no_entity"),
        (change("shorts.short_1.screens.1.first", 4), "wrong_range"),
        (change("shorts.short_1.screens.0.last", 1), "wrong_range"),
        (
            change("shorts.x", lambda all_: all_["short_1"].model_copy(update={"id": "x"})),
            "two_shorts",
        ),
    ],
)
def test_a_wrong_project_is_refused(edit, code):
    project = sample()
    edit(project)
    report = checks.check(project)
    assert code in [note["code"] for note in report.problems]
    with pytest.raises(CadrikaError):
        checks.require_right(project)


@pytest.mark.parametrize(
    ("edit", "code"),
    [
        (change("clips.clip_a.enabled", False), "empty_sheet"),
        (change("clips.clip_a.recording_id", "rec_call"), "one_file"),
        (change("recordings.rec_solo.members.0.src_offset", 5), "one_file"),
        (change("sheets.sheet_main.rate", (30, 1)), "other_rate"),
        (change("clips.clip_a.src_audio_shift", 5), "no_shift"),
        (change("cuts.cut_mute.state", "applied"), "no_mute"),
    ],
)
def test_what_cannot_be_rendered_is_right_all_the_same(edit, code):
    project = sample()
    project.sheets["sheet_main"].tracks[0].enabled = False
    checks.require_renderable(project, project.sheets["sheet_main"])
    edit(project)
    report = checks.check(project)
    assert report.problems == []
    assert [note["code"] for note in report.blockers["sheet_main"]] == [code]
    with pytest.raises(CadrikaError) as caught:
        checks.require_renderable(project, project.sheets["sheet_main"])
    assert caught.value.code == "not_renderable"


def test_a_cut_that_is_still_on_the_sheet_is_a_warning():
    project = sample()
    project.clips["clip_a"].out_frames = 91
    assert [note["code"] for note in checks.check(project).warnings] == ["cut_is_heard"]


@pytest.mark.parametrize(
    ("section", "entity"),
    [
        ("protected", {"id": "x", "recording_id": "r", "src_in": 0, "src_out": 1, "reason": ""}),
        ("protected", {"id": "x", "recording_id": "r", "src_in": 0, "src_out": 1}),
        ("clips", {"id": "x", "recording_id": "r", "src_in": 0, "out_frames": 0}),
        ("clips", {"id": "x", "recording_id": "r", "src_in": -1, "out_frames": 1}),
        ("clips", {"id": "x", "recording_id": "r", "src_in": 0.5, "out_frames": 1}),
        ("sheets", {"id": "x", "name": "x", "rate": [2997, 100]}),
        ("sheets", {"id": "x", "name": "x", "rate": [30.0, 1]}),
        ("sheets", {"id": "x", "name": "x", "rate": 30}),
        ("recordings", {"id": "x", "name": "x", "members": []}),
        ("media", {"id": "x", "files": [{"sha256": SUM[1:], "size": 1, "name": "x"}]}),
    ],
)
def test_a_wrong_field_is_refused(section, entity):
    raw = json.loads(dump(sample()))
    raw[section]["x"] = entity
    with pytest.raises(CadrikaError) as caught:
        parse(json.dumps(raw).encode())
    assert caught.value.code == "wrong_project"
    assert caught.value.details[0]["where"].startswith(section)
