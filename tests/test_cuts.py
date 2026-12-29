"""Cuts by the hundred: the same as one by one, and never applied unseen."""

import json
import random

import pytest
import video_lab
from sample_project import sample

from cadrika.core import changes, cuts, sheets
from cadrika.core.errors import CadrikaError
from cadrika.store.folder import Call, ProjectFolder

FRAME = 8000


@pytest.fixture
def one(cadrika, films):
    cadrika("project.create", name="demo")
    cadrika("media.add", path=films())
    cadrika("sheet.append")
    return cadrika


@pytest.fixture
def propose(one, tmp_path):
    def call(*ranges, **options):
        file = tmp_path / "cuts.json"
        file.write_text(
            json.dumps([{"src_in": a, "src_out": b, "reason": "a pause"} for a, b in ranges])
        )
        return one("cuts.propose", cuts=file, **options)

    return call


def pieces(one):
    return [(clip["src_in"] // FRAME, clip["out_frames"]) for clip in one("project.show")["clips"]]


def test_from_a_list_to_a_film(one, propose, tmp_path):
    folder = ProjectFolder(tmp_path / "project")
    whole = pieces(one)
    assert propose((1, 2), (3.55, "0:04"), (3.9, 4.5))["proposed"] == 3
    assert pieces(one) == whole
    proposed = folder.load()
    seen = one("cuts.preview")
    assert (seen["cuts"], seen["removed_frames"], seen["conflicts"]) == (3, 58, [])
    assert seen["reasons"] == {"a pause": {"cuts": 3, "seconds": 2.033}}
    assert seen["length"] == {"before": "0:00:06.000", "after": "0:00:04.067"}
    assert folder.load() == proposed
    answer = one("cuts.apply", seen=seen["seen"])
    assert (answer["applied"], answer["removed_frames"]) == (3, 58)
    assert pieces(one) == [(0, 30), (60, 47), (135, 45)]
    kept = [*range(30), *range(60, 107), *range(135, 180)]
    assert video_lab.numbers(one("render.start")["file"]) == kept
    one("sheet.undo")
    undone = folder.load()
    undone.revision = proposed.revision
    assert undone == proposed


def test_nothing_is_applied_unseen(one, propose):
    propose((1, 2))
    assert one("cuts.apply")["error"]["code"] == "bad_arguments"
    assert one("cuts.apply", seen="")["error"]["code"] == "not_seen"
    seen = one("cuts.preview")["seen"]
    assert one("cuts.preview")["seen"] == seen
    for later in (
        lambda: propose((3, 4)),
        lambda: one("sheet.cut", src_in=5, src_out=6, reason="by hand"),
        lambda: one("protect.add", src_in=2, src_out=3, reason="a silence that is meant"),
        lambda: one("cuts.reject", cuts=one("cuts.list")["cuts"][0]["id"]),
    ):
        assert later()["ok"]
        assert one("cuts.apply", seen=seen)["error"]["code"] == "not_seen"
        seen = one("cuts.preview")["seen"]
    assert one("cuts.apply", seen=seen)["removed_frames"] == 30
    assert one("cuts.preview")["error"]["code"] == "nothing_to_cut"
    assert one("cuts.apply", seen=seen)["error"]["code"] == "nothing_to_cut"


def test_a_protected_range_holds(one, propose):
    propose((1, 2), (3, 4), (4.5, 5))
    kept = one("protect.add", src_in=2, src_out="3.1", reason="meant")["protected"]
    seen = one("cuts.preview")
    # A cut may end where the protected range begins.
    assert [(item["src"], item["protected"]) for item in seen["conflicts"]] == [
        ("0:00:03.000 - 0:00:04.000", kept["id"])
    ]
    error = one("cuts.apply", seen=seen["seen"])["error"]
    assert (error["code"], error["details"]) == ("protected", seen["conflicts"])
    one("cuts.reject", cuts=seen["conflicts"][0]["id"])
    assert one("cuts.apply", seen=one("cuts.preview")["seen"])["applied"] == 2
    # One cut that is meant is not made in bulk.
    assert one("sheet.cut", src_in=3, src_out=4, reason="meant")["removed_frames"] == 30


def test_a_cut_and_a_protected_range_may_meet_between_two_frames(one, propose):
    """Both name 3.01 s, and the cut ends on the frame after it or before it."""
    for at, frame in (("3.01", 90), ("4.02", 121)):
        propose((float(at) - 0.5, float(at)))
        one("protect.add", src_in=at, src_out=float(at) + 0.3, reason="meant")
        seen = one("cuts.preview")
        assert seen["conflicts"] == []
        assert one("cuts.apply", seen=seen["seen"])["ok"]
        assert frame in [first for first, _length in pieces(one)]


def test_a_rejected_cut_does_not_come_back(one, propose):
    propose((1, 2), (3, 4))
    first, second = one("cuts.list")["cuts"]
    assert one("cuts.reject", cuts=f"{first['id']},{second['id']}")["rejected"] == 2
    again = propose((1, 2), (3, 4), (3, 4), (5, 6), (5, 6))
    assert (again["proposed"], again["known_before"]) == (1, {"rejected": 3, "proposed": 1})
    error = one("cuts.reject", cuts=f"{first['id']},cut_none")["error"]
    assert error["code"] == "not_proposed"
    assert [item["state"] for item in error["details"]] == ["rejected", None]
    assert one("cuts.list", state="rejected")["total"] == 2


def test_the_list_comes_in_pages(one, propose):
    propose((5, 6), (1, 2), (3, 4))
    first = one("cuts.list", limit=2)
    rest = one("cuts.list", limit=2, cursor=first["next"])
    assert (first["total"], rest["next"]) == (3, None)
    assert [cut["src"][:11] for cut in first["cuts"] + rest["cuts"]] == [
        *("0:00:01.000", "0:00:03.000", "0:00:05.000")
    ]


def test_the_preview_shows_what_is_worth_a_look(one, propose):
    one("sheet.cut", src_in=5, src_out=6, reason="x")
    propose((1, 2), (2.1, 4.5), (5.2, 5.8))
    seen = one("cuts.preview")
    assert seen["longest"][0]["seconds"] == 2.4
    assert seen["shortest_left"][0] == {"src_in": "0:00:02.000", "seconds": 0.1}
    assert [cut["src"] for cut in seen["not_on_the_sheet"]] == ["0:00:05.200 - 0:00:05.800"]


def test_every_wrong_cut_is_told_at_once(one, propose, tmp_path):
    error = propose((1, 2), (3, 3.001), (5, 4), (9, 10))["error"]
    assert (error["code"], [item["argument"] for item in error["details"]]) == (
        *("empty_range", ["cuts.1", "cuts.2", "cuts.3"]),
    )
    error = propose(("soon", 2), (1, True))["error"]
    assert [item["argument"] for item in error["details"]] == ["cuts.0.src_in", "cuts.1.src_out"]
    assert one("cuts.list")["total"] == 0
    assert one("cuts.propose", cuts=tmp_path / "none.json")["error"]["code"] == "no_file"
    (tmp_path / "cuts.json").write_text("[1,")
    assert one("cuts.propose", cuts=tmp_path / "cuts.json")["error"]["code"] == "bad_arguments"


def track(project):
    sheet = project.sheets["sheet_main"]
    clips = [project.clips[name] for name in sheet.main]
    return [(clip.recording_id, clip.src_in, clip.out_frames, clip.enabled) for clip in clips]


@pytest.mark.parametrize("seed", range(20))
def test_many_at_once_are_the_same_as_one_by_one(seed):
    """At 30000/1001, over clips that repeat a time of the recording and are out of order."""
    order = random.Random(seed)
    single = sample()
    for _ in range(4):
        start = order.randrange(0, 40)
        sheets.append(
            single,
            sheets.Append(
                src_in=start, src_out=start + 15, sheet="sheet_main", recording="rec_solo"
            ),
        )
    many = single.model_copy(deep=True)
    wanted = []
    for _ in range(order.randrange(1, 60)):
        start = order.uniform(0, 55)
        wanted.append({"src_in": start, "src_out": start + order.uniform(0.05, 2), "reason": "x"})
    where = {"sheet": "sheet_main", "recording": "rec_solo"}
    taken = 0
    for cut in wanted:
        try:
            taken += sheets.cut(single, sheets.CutOut(**cut, **where))["removed_frames"]
        except CadrikaError as error:
            assert error.code == "nothing_to_cut"
    many.protected.clear()
    cuts.propose(many, cuts.Propose(cuts=wanted, **where))
    seen = cuts.preview(many, cuts.Preview(sheet="sheet_main"))
    made = cuts.apply(many, cuts.Apply(seen=seen["seen"], sheet="sheet_main"))
    assert track(many) == track(single)
    assert made["removed_frames"] == seen["removed_frames"] == taken


def test_a_thousand_names_are_not_an_answer(tmp_path):
    folder = ProjectFolder(tmp_path / "project")
    folder.create(sample())
    wanted = [
        {"src_in": number / 5, "src_out": number / 5 + 0.1, "reason": "x"} for number in range(250)
    ]
    where = {"sheet": "sheet_main", "recording": "rec_solo"}
    answer = folder.commit(
        lambda project: cuts.propose(project, cuts.Propose(cuts=wanted, **where)), Call("test")
    )
    assert len(answer["touched"]["added"]) == changes.NAMED
    assert answer["touched"]["not_named"] == {"added": 250 - changes.NAMED}
