"""Pauses by loudness: what is silence, what stays of it, and what is never touched.

The sound is made here, number by number. How well this works on speech is measured on real
calls, outside the repository.
"""

import numpy as np
import pytest
import video_lab
from conftest import sound, write

from cadrika.core import time
from cadrika.montage import pauses
from cadrika.store.folder import ProjectFolder

RULE = pauses.Rule(60, 18, 22)


def pieces(tmp_path, *parts, quieter_than=-45):
    levels = pauses.loudness(write(tmp_path / "sound.wav", sound(*parts)))
    found = pauses.wanted(pauses.silences(levels, quieter_than), len(levels), RULE)
    return [(cut.src_in / time.TICKS, cut.src_out / time.TICKS) for cut in found]


def test_the_loudness_is_what_was_put_in(tmp_path):
    levels = pauses.loudness(write(tmp_path / "a.wav", sound((1, -20), (1, None), (1, -60))))
    assert len(levels) == 300
    for part, level in ((levels[:100], -20), (levels[100:200], -180), (levels[200:], -60)):
        assert np.abs(part - level).max() < 1.5


@pytest.mark.parametrize("pause", [None, -90, -60, -50])
def test_a_long_pause_becomes_a_short_one(tmp_path, pause):
    assert pieces(tmp_path, (1, -20), (1.5, pause), (1, -20)) == [(1.18, 2.28)]


def test_a_pause_that_is_not_long_stays(tmp_path):
    assert pieces(tmp_path, (1, -20), (0.6, -70), (1, -20), (0.61, -70), (1, -20)) == [(2.78, 2.99)]


def test_a_click_does_not_save_a_pause(tmp_path):
    """The margins are put after the clicks are dropped, or both halves would keep theirs."""
    click = (1, -20), (0.7, -70), (0.04, -10), (0.7, -70), (1, -20)
    assert pieces(tmp_path, *click) == [(1.18, 2.22)]
    word = (1, -20), (0.7, -70), (0.05, -10), (0.7, -70), (1, -20)
    assert pieces(tmp_path, *word) == [(1.18, 1.48), (1.93, 2.23)]


def test_a_stop_inside_a_word_is_not_silence(tmp_path):
    stops = [part for _ in range(20) for part in ((0.06, -20), (0.07, -70))]
    assert pieces(tmp_path, *stops, (1, -20)) == []


def test_a_quiet_voice_beside_a_loud_one(tmp_path):
    talk = (2, -15), (0.3, -70), (2, -40), (0.3, -70), (2, -15)
    assert pieces(tmp_path, *talk) == []
    # What the threshold cannot do: this voice is under it, and the whole of it would go.
    talk = (2, -15), (0.3, -70), (2, -50), (0.3, -70), (2, -15)
    assert pieces(tmp_path, *talk) == [(2.18, 4.38)]


def test_the_ends_have_margins_of_their_own(tmp_path):
    talk = (4, -70), (1, -20), (5, None)
    assert pieces(tmp_path, *talk) == [(0, 3.7), (6.5, 10)]
    assert pieces(tmp_path, (0.3, -70), (1, -20), (1.5, -70)) == []
    assert pieces(tmp_path, (3, -70)) == []


@pytest.fixture
def call(talk):
    """A call of a minute: talk with a pause of a second after every four."""

    def start(speech=-18, floor=-70):
        return talk(*(part for _ in range(12) for part in ((4, speech), (1, floor))))

    return start


def proposed(one):
    return [float(cut["src"][5:11]) for cut in one("cuts.list")["cuts"]]


def test_from_a_recording_to_a_proposal(call, tmp_path):
    one = call()
    answer = one("cuts.find_pauses")
    assert (answer["found"], answer["proposed"], answer["left_out"]) == (11, 11, {})
    assert answer["levels"]["quieter_than"] == -45
    assert abs(answer["levels"]["speech"] + 18) < 2
    project = ProjectFolder(tmp_path / "project").load()
    for number, cut in enumerate(sorted(project.cuts.values(), key=lambda cut: cut.src_in)):
        assert (cut.edge, cut.state, cut.reason) == ("pause", "proposed", "pause")
        # The sound of a call comes through AAC: an edge moves by a few windows at most.
        assert abs(cut.src_asked_in / time.TICKS - (5 * number + 4.18)) < 0.05
        assert abs(cut.src_asked_out / time.TICKS - (5 * number + 4.78)) < 0.05
    seen = one("cuts.preview")
    assert one("cuts.apply", seen=seen["seen"])["applied"] == 11
    again = one("cuts.find_pauses")
    assert (again["proposed"], again["left_out"]) == (0, {"inside_other_cuts": 11})


def test_a_search_replaces_the_one_before_and_respects_people(call, tmp_path):
    one = call()
    one("cuts.find_pauses")
    first = one("cuts.list")["cuts"]
    one("cuts.reject", cuts=first[0]["id"])
    one("protect.add", src_in=9, src_out=10, reason="a silence that is meant")
    one("sheet.cut", src_in=12, src_out=16, reason="by hand")
    file = tmp_path / "cuts.json"
    file.write_text('[{"src_in": 17, "src_out": 21, "reason": "off the topic"}]')
    one("cuts.propose", cuts=file)
    answer = one("cuts.find_pauses", keep_after=250, keep_before=250)
    assert answer["left_out"] == {"rejected_before": 1, "protected": 1, "inside_other_cuts": 2}
    assert answer["proposed"] == 7
    assert [round(start) for start in proposed(one)] == [17, *range(24, 55, 5)]


@pytest.mark.parametrize(("speech", "floor"), [(-18, -50), (-35, -80)])
def test_unusual_levels_are_told_and_nothing_is_guessed(call, speech, floor):
    one = call(speech, floor)
    error = one("cuts.find_pauses")["error"]
    assert error["code"] == "unusual_levels"
    assert abs(error["details"][0]["speech"] - speech) < 2
    assert one("cuts.list")["total"] == 0
    assert one("cuts.find_pauses", quieter_than=-42)["proposed"] == 11


def test_what_cannot_be_searched(cadrika, tmp_path):
    film = video_lab.numbered(tmp_path / "mute.mp4", sound="")
    cadrika("project.create", name="mute")
    cadrika("media.add", path=film)
    cadrika("sheet.append")
    assert cadrika("cuts.find_pauses")["error"]["code"] == "no_sound"
    kept = cadrika("cuts.find_pauses", keep_after=400, keep_before=200)
    assert kept["error"]["code"] == "bad_arguments"
