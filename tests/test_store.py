"""The project folder survives a crash at any point, and undo brings back the very bytes."""

import json
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from sample_project import AT, HUMAN, sample

from cadrika.core import changes, sheets
from cadrika.core.errors import CadrikaError
from cadrika.core.migrations import STEPS, upgrade
from cadrika.core.model import SCHEMA_VERSION, Comment, new_id
from cadrika.platform import files
from cadrika.store import folder as store
from cadrika.store.folder import Call, ProjectFolder, dump


@pytest.fixture
def folder(tmp_path):
    made = ProjectFolder(tmp_path / "project")
    made.create(sample())
    return made


def again(folder):
    """The same folder as another run of the program sees it."""
    return ProjectFolder(folder.path)


def rename(name):
    def edit(project):
        project.participants["person_2"].name = name
        return {"name": name}

    return edit


def content(project):
    raw = project.model_dump(mode="json")
    del raw["revision"]
    return raw


def random_edit(order):
    """An edit of the main track: mostly cuts, as on a real call, with moves and removals."""

    def edit(project):
        sheet = project.sheets["sheet_main"]
        clip = project.clips[order.choice(sheet.main)]
        kind = order.random()
        if len(sheet.main) > 3 and kind < 0.1:
            main = [name for name in sheet.main if name != clip.id]
            main.insert(order.randrange(len(main) + 1), clip.id)
            sheet.main = main
        elif len(sheet.main) > 6 and kind < 0.2 and clip.id != "clip_a":
            sheet.main = [name for name in sheet.main if name != clip.id]
            del project.clips[clip.id]
        elif clip.out_frames > 8 and clip.id != "clip_b":
            first = order.randrange(1, clip.out_frames - 5)
            arguments = sheets.CutOut(
                src_in=f"{clip.src_in + first * 8008}t",
                src_out=f"{clip.src_in + (first + order.randint(1, 4)) * 8008}t",
                reason="random",
                sheet="sheet_main",
                recording="rec_solo",
            )
            sheets.cut(project, arguments)
        else:
            clip.meta = {"touched": order.random()}
        return {}

    return edit


def long_sample():
    """One long clip to cut from, and no clip whose range would meet the others."""
    project = sample()
    project.clips["clip_a"].out_frames = 1500
    return project


# --- undo and redo ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(4))
def test_random_edits_are_undone_to_the_byte(seed):
    """The same as in a folder, without the disk: 4 times 250 edits."""
    order = random.Random(seed)
    project = long_sample()
    states, log = [dump(project)], []
    for _ in range(250):
        before = project.model_dump(mode="json")
        random_edit(order)(project)
        change = changes.difference(before, project.model_dump(mode="json"))
        # From disk an entry comes as JSON, so that is what has to be enough.
        log.append(json.loads(json.dumps(change)))
        states.append(dump(project))
    raw = json.loads(states[-1])
    for change, state in zip(reversed(log), reversed(states[:-1]), strict=True):
        raw = changes.apply(raw, changes.reverse(change))
        assert store._encode(raw) == state
    for change, state in zip(log, states[1:], strict=True):
        raw = changes.apply(raw, change)
        assert store._encode(raw) == state


def test_undo_and_redo_in_a_folder(tmp_path):
    folder = ProjectFolder(tmp_path / "project")
    folder.create(long_sample())
    order = random.Random(3)
    states = [content(folder.load())]
    for _ in range(40):
        folder.commit(random_edit(order), Call("test"))
        states.append(content(folder.load()))
    folder = again(folder)
    for state in reversed(states[:-1]):
        folder.undo(Call("undo"))
        assert content(folder.load()) == state
    with pytest.raises(CadrikaError, match="nothing to undo"):
        folder.undo(Call("undo"))
    folder = again(folder)
    for state in states[1:]:
        folder.redo(Call("redo"))
        assert content(folder.load()) == state
    with pytest.raises(CadrikaError, match="nothing to redo"):
        folder.redo(Call("redo"))
    assert folder.load().revision == 7 + 3 * 40


def test_a_new_edit_ends_what_could_be_redone(folder):
    folder.commit(rename("one"), Call("test"))
    folder.undo(Call("undo"))
    folder.commit(rename("two"), Call("test"))
    with pytest.raises(CadrikaError, match="nothing to redo"):
        folder.redo(Call("redo"))
    folder.undo(Call("undo"))
    assert content(folder.load()) == content(sample())


def test_a_batch_is_one_step(folder):
    folder.commit(rename("owner"), Call("test"))
    for name in ("a", "b", "c"):
        folder.commit(rename(name), Call("test", batch="agent-1"))
    answer = folder.undo(Call("undo"))
    assert answer["undone"] == {
        **{"edits": 3, "batch": "agent-1", "tools": ["test"], "made_revisions": [9, 11]}
    }
    assert folder.load().participants["person_2"].name == "owner"
    folder.redo(Call("redo"))
    assert folder.load().participants["person_2"].name == "c"


def test_a_batch_from_under_other_edits(folder):
    def caption(project):
        project.participants["person_1"].caption = "changed later"
        return {}

    folder.commit(rename("agent"), Call("test", batch="agent-1"))
    folder.commit(caption, Call("test"))
    folder.undo(Call("undo"), batch="agent-1")
    people = folder.load().participants
    assert (people["person_2"].name, people["person_1"].caption) == ("Speaker two", "changed later")

    folder.commit(rename("agent"), Call("test", batch="agent-2"))
    folder.commit(rename("owner"), Call("test"))
    before = folder.load()
    with pytest.raises(CadrikaError) as caught:
        folder.undo(Call("undo"), batch="agent-2")
    assert caught.value.code == "changed_since"
    assert caught.value.details == [{"where": "participants/person_2"}]
    assert folder.load() == before


def test_undo_does_not_unsay_a_comment(folder):
    comment = Comment(
        **{"id": new_id("comment"), "recording_id": "rec_solo", "src_in": 5, "text": "later"},
        **{"author": HUMAN, "channel": "test", "at": AT},
    )

    def say(project):
        project.comments[comment.id] = comment
        return {}

    folder.commit(rename("one"), Call("test"))
    folder.commit(say, Call("test"))
    folder.undo(Call("undo"))
    project = folder.load()
    assert comment.id in project.comments
    assert project.participants["person_2"].name == "Speaker two"
    with pytest.raises(CadrikaError, match="nothing to undo"):
        folder.undo(Call("undo"))


# --- one writer, one edit ---------------------------------------------------------------------


def test_the_same_request_is_made_once(folder):
    call = Call("test", {"name": "one"}, key="key-1", expected_revision=7)
    first = folder.commit(rename("one"), call)
    folder.commit(rename("two"), Call("test"))
    # Repeated after a lost answer: the old revision must not turn it into an error.
    repeated = again(folder).commit(rename("one"), call)
    assert repeated == {**first, "repeated": True}
    assert folder.load().participants["person_2"].name == "two"
    with pytest.raises(CadrikaError) as caught:
        folder.commit(rename("x"), Call("test", {"name": "x"}, key="key-1"))
    assert caught.value.code == "key_reused"


def test_an_edit_of_an_old_revision_is_refused(folder):
    folder.commit(rename("one"), Call("test", expected_revision=7))
    with pytest.raises(CadrikaError) as caught:
        folder.commit(rename("two"), Call("test", expected_revision=7))
    assert caught.value.code == "revision_changed"
    assert folder.load().participants["person_2"].name == "one"


def test_nothing_is_written_when_nothing_changes(folder):
    size = folder.journal.path.stat().st_size
    data = folder.file.read_bytes()
    assert folder.commit(lambda _project: {}, Call("test"))["changed"] is False
    assert folder.commit(rename("x"), Call("test", dry_run=True))["changed"] is False

    def wrong(project):
        project.sheets["sheet_main"].main = []
        return {}

    with pytest.raises(CadrikaError) as caught:
        folder.commit(wrong, Call("test"))
    assert caught.value.code == "wrong_project"
    assert (folder.journal.path.stat().st_size, folder.file.read_bytes()) == (size, data)


def test_two_writers_do_not_lose_edits(folder):
    def write(number):
        for turn in range(10):

            def edit(project, name=f"{number}-{turn}"):
                project.participants["person_2"].caption += f"{name} "
                return {}

            again(folder).commit(edit, Call("test"))

    writers = [threading.Thread(target=write, args=(number,)) for number in range(4)]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join()
    project = again(folder).load()
    assert project.revision == 7 + 40
    assert len(project.participants["person_2"].caption.split()) == 40


HOLDER = """
import sys, time
from pathlib import Path
from cadrika.platform import files
with files.locked(Path(sys.argv[1]), 1) as taken:
    print(taken, flush=True)
    time.sleep(60)
"""


def test_a_lock_is_between_programs_and_dies_with_its_holder(tmp_path):
    path = tmp_path / "locks" / "one"
    holder = subprocess.Popen([sys.executable, "-c", HOLDER, path], stdout=subprocess.PIPE)
    try:
        assert holder.stdout.readline().strip() == b"True"
        with files.locked(path, 0.1) as taken:
            assert not taken
    finally:
        holder.kill()
        holder.wait()
        holder.stdout.close()
    with files.locked(path, 5) as taken:
        assert taken


def test_a_busy_project_says_so(folder, monkeypatch):
    monkeypatch.setattr(store, "LOCK_SECONDS", 0.05)
    with again(folder)._lock(), pytest.raises(CadrikaError) as caught:
        folder.commit(rename("x"), Call("test"))
    assert (caught.value.code, caught.value.retryable) == ("project_busy", True)


def test_a_file_is_replaced_while_others_read_it(folder):
    """On Windows an open file cannot be replaced, and there is always somebody reading."""
    stop = threading.Event()
    seen = []

    def read():
        while not stop.is_set():
            with open(folder.file, "rb") as file:
                seen.append(json.loads(file.read())["revision"])
                time.sleep(0.002)
            time.sleep(0.01)

    readers = [threading.Thread(target=read) for _ in range(3)]
    for reader in readers:
        reader.start()
    try:
        for number in range(30):
            answer = folder.commit(rename(str(number)), Call("test"))
            assert answer["warnings"] == []
    finally:
        stop.set()
        for reader in readers:
            reader.join()
    assert folder.load().revision == 37
    assert seen


def test_a_file_held_open_all_the_time_loses_no_edit(folder, monkeypatch):
    """Windows cannot replace it at all, so the file follows as soon as it is free."""
    monkeypatch.setattr(files, "BUSY_SECONDS", 0.1)
    with open(folder.file, "rb"):
        answer = folder.commit(rename("held"), Call("test"))
        assert answer["changed"] is True
        assert [note["code"] for note in answer["warnings"]] in ([], ["file_is_behind"])
        assert again(folder).load().participants["person_2"].name == "held"
    answer = again(folder).commit(rename("free"), Call("test"))
    assert (answer["revision"], answer["warnings"]) == (9, [])
    assert b'"free"' in folder.file.read_bytes()
    folder.undo(Call("undo"))
    folder.undo(Call("undo"))
    assert content(folder.load()) == content(sample())


# --- crashes ----------------------------------------------------------------------------------


class Crash(BaseException):
    """The power went off: nothing after this line runs."""


def crash_at(monkeypatch, point):
    """Stop at one of the steps of a write, each of them half done or not begun."""
    append, replace = files.append, files.replace

    def broken_append(target, data):
        if point == "before the line":
            raise Crash
        if point == "in the line":
            append(target, data[: len(data) // 2])
            raise Crash
        append(target, data)
        if point == "after the line":
            raise Crash

    def broken_replace(source, target):
        if point == "before the file" and target.name == "project.json":
            raise Crash
        replace(source, target)
        if point == "after the file" and target.name == "project.json":
            raise Crash

    monkeypatch.setattr(files, "append", broken_append)
    monkeypatch.setattr(files, "replace", broken_replace)


@pytest.mark.parametrize(
    ("point", "made"),
    [
        ("before the line", False),
        ("in the line", False),
        ("after the line", True),
        ("before the file", True),
        ("after the file", True),
    ],
)
@pytest.mark.parametrize("edits_before", [0, 2])
def test_a_crash_loses_no_edit(folder, monkeypatch, point, made, edits_before):
    for number in range(edits_before):
        folder.commit(rename(f"before {number}"), Call("test"))
    before = folder.load()
    with monkeypatch.context() as patch, pytest.raises(Crash):
        crash_at(patch, point)
        folder.commit(rename("crash"), Call("test", key="key"))

    # A reader sees one of the two states, never a mixture, and repairs nothing.
    data = folder.file.read_bytes()
    after = again(folder).load()
    assert after.participants["person_2"].name == "crash" if made else after == before
    assert folder.file.read_bytes() == data

    # The next writer goes on from there, and the request repeated after the crash is one edit.
    folder = again(folder)
    answer = folder.commit(rename("crash"), Call("test", key="key"))
    assert answer.get("repeated", False) is made
    assert answer["warnings"] == []
    assert folder.load().revision == before.revision + 1
    folder.commit(rename("next"), Call("test"))
    folder.undo(Call("undo"))
    folder.undo(Call("undo"))
    assert content(folder.load()) == content(before)
    assert folder.path.joinpath("journal.torn").exists() is (point == "in the line")


def test_the_file_may_follow_later(folder, monkeypatch):
    with monkeypatch.context() as patch:

        def refuse(source, target):
            raise PermissionError("in use")

        patch.setattr(files, "replace", refuse)
        answer = folder.commit(rename("late"), Call("test"))
    assert answer["changed"] is True
    assert [note["code"] for note in answer["warnings"]] == ["file_is_behind"]
    assert b"late" not in folder.file.read_bytes()
    assert again(folder).load().participants["person_2"].name == "late"
    again(folder).commit(rename("next"), Call("test"))
    assert folder.load().revision == 9


# --- other hands -------------------------------------------------------------------------------


def test_a_file_changed_by_hand_closes_the_journal(folder):
    folder.commit(rename("one"), Call("test"))
    raw = json.loads(folder.file.read_bytes())
    raw["participants"]["person_2"]["name"] = "by hand"
    folder.file.write_text(json.dumps(raw), encoding="utf-8")
    assert again(folder).load().participants["person_2"].name == "by hand"
    folder = again(folder)
    answer = folder.commit(rename("two"), Call("test"))
    assert [note["code"] for note in answer["warnings"]] == ["changed_outside"]
    assert (folder.path / "journal-000008.jsonl").exists()
    assert folder.journal.header["reason"] == "changed outside"
    # 8 was the state before, so the one made by hand is 9 and the edit is 10.
    assert folder.load().revision == 10
    folder.undo(Call("undo"))
    assert folder.load().participants["person_2"].name == "by hand"
    with pytest.raises(CadrikaError, match="nothing to undo"):
        folder.undo(Call("undo"))


def test_an_older_copy_put_back_gets_a_new_number(folder):
    old = folder.file.read_bytes()
    for name in ("one", "two"):
        folder.commit(rename(name), Call("test"))
    folder.file.write_bytes(old)
    answer = again(folder).commit(rename("three"), Call("test"))
    assert answer["revision"] == 11


def test_a_project_without_a_journal_gets_one(folder):
    folder.journal.path.unlink()
    folder = again(folder)
    answer = folder.commit(rename("one"), Call("test"))
    assert (answer["revision"], answer["warnings"]) == (8, [])
    folder.undo(Call("undo"))
    assert content(folder.load()) == content(sample())


@pytest.mark.parametrize("line", [b'{"kind":"later","seq":9}\n', b"not json\n", b"[]\n"])
def test_a_line_from_another_program_is_kept_and_stops_undo(folder, line):
    folder.commit(rename("one"), Call("test"))
    folder.commit(rename("two"), Call("test"))
    lines = folder.journal.path.read_bytes().splitlines(keepends=True)
    folder.journal.path.write_bytes(b"".join([*lines[:2], line, lines[2]]))
    folder = again(folder)
    folder.undo(Call("undo"))
    assert folder.load().participants["person_2"].name == "one"
    with pytest.raises(CadrikaError, match="is not understood"):
        folder.undo(Call("undo"))
    assert line in folder.journal.path.read_bytes()


@pytest.mark.parametrize("data", [b"", b"rubbish\n", b'{"journal":2}\n'])
def test_a_journal_that_is_not_one_is_set_aside(folder, data):
    folder.journal.path.write_bytes(data)
    assert again(folder).load() == sample()
    answer = again(folder).commit(rename("one"), Call("test"))
    assert [note["code"] for note in answer["warnings"]] == ["changed_outside"]
    assert (folder.path / "journal-000007.jsonl").read_bytes() == data


# --- upgrades ----------------------------------------------------------------------------------


@pytest.fixture
def next_version(monkeypatch):
    """This program, one schema version later: a step that changes the name of the project."""

    def step(raw):
        return raw | {"name": raw["name"] + " upgraded"}

    def begin():
        monkeypatch.setattr(store, "STEPS", (*STEPS, step))
        monkeypatch.setattr(
            store,
            "upgrade",
            lambda raw: upgrade(raw, (*STEPS, step)) | {"schema_version": SCHEMA_VERSION},
        )

    return begin


def test_an_upgrade_keeps_the_old_file_and_closes_the_journal(folder, next_version):
    folder.commit(rename("one"), Call("test"))
    old = folder.file.read_bytes()
    next_version()
    folder = again(folder)
    assert folder.load().name == "sample upgraded"
    assert folder.file.read_bytes() == old, "reading writes nothing"

    project = folder._open()
    assert (project.name, project.revision) == ("sample upgraded", 9)
    assert (folder.path / f"project.pre-v{SCHEMA_VERSION}.json").read_bytes() == old
    assert (folder.path / "journal-000008.jsonl").exists()
    assert folder.journal.header["reason"] == "upgraded"


def test_an_edit_lost_from_the_file_survives_the_upgrade(folder, next_version, monkeypatch):
    """The old program died between the journal and the file, the new one opens the project."""
    with monkeypatch.context() as patch, pytest.raises(Crash):
        crash_at(patch, "after the line")
        folder.commit(rename("last words"), Call("test"))
    assert b"last words" not in folder.file.read_bytes()
    next_version()
    # Sections a later version adds are not in an old file.
    monkeypatch.setattr(changes, "SECTIONS", (*changes.SECTIONS, "section_of_the_next_version"))
    assert again(folder).load().participants["person_2"].name == "last words"
    project = again(folder)._open()
    assert (project.name, project.participants["person_2"].name) == (
        *("sample upgraded", "last words"),
    )
    assert b"last words" in (folder.path / f"project.pre-v{SCHEMA_VERSION}.json").read_bytes()


def test_no_copy_no_upgrade(folder, next_version, monkeypatch):
    old = folder.file.read_bytes()
    next_version()
    write = files.write_atomic

    def full(target, data):
        if target.name.startswith("project.pre-"):
            raise OSError("no space left")
        write(target, data)

    monkeypatch.setattr(files, "write_atomic", full)
    with pytest.raises(OSError, match="no space"):
        again(folder)._open()
    assert folder.file.read_bytes() == old


def test_another_old_copy_is_not_overwritten(folder, next_version):
    first = folder.path / f"project.pre-v{SCHEMA_VERSION}.json"
    first.write_bytes(b"something else")
    old = folder.file.read_bytes()
    next_version()
    again(folder)._open()
    assert first.read_bytes() == b"something else"
    assert (folder.path / f"project.pre-v{SCHEMA_VERSION}-2.json").read_bytes() == old


@pytest.mark.parametrize("version", [1, 2])
def test_an_older_project_becomes_version_4(tmp_path, version):
    """The real steps, on the frozen files and with an edit on top."""
    folder = ProjectFolder(tmp_path / "project")
    folder.path.mkdir()
    old = (Path(__file__).parent / "data" / f"project_v{version}.json").read_bytes()
    folder.file.write_bytes(old)
    assert folder.load().chapters == {}
    assert folder.file.read_bytes() == old, "reading writes nothing"
    folder.commit(rename("new"), Call("test"))
    raw = json.loads(folder.file.read_bytes())
    assert (raw["schema_version"], raw["chapters"]) == (4, {})
    assert {cut["doubt"] for cut in raw["cuts"].values()} == {""}
    assert len(raw["masks"]) == len(raw["scenes"]) == version - 1
    assert (folder.path / f"project.pre-v{version}.json").read_bytes() == old
    folder.undo(Call("test"))
    before = json.loads(old)
    for cut in before["cuts"].values():
        cut["doubt"] = ""
    for scene in before.get("scenes", {}).values():
        for window in scene["windows"]:
            window["retouch"] = 0
    after = json.loads(folder.file.read_bytes())
    for name in before.keys() - {"schema_version", "revision"}:
        assert after[name] == before[name], name
