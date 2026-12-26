"""Whole numbers in, whole numbers out, and no error that adds up."""

import random
from bisect import bisect_right
from fractions import Fraction

import pytest

from cadrika.core import time


@pytest.mark.parametrize("rate", time.RATES)
def test_frames_and_ticks_there_and_back(rate):
    step = time.frame_ticks(rate)
    for frame in (0, 1, 2, 29, 1001, 107892, 648000):
        ticks = frame * step
        assert Fraction(ticks, time.TICKS) == Fraction(frame * rate[1], rate[0])
        assert ticks // step == frame
        assert time.ticks_up(time.ticks_to_seconds(ticks)) == ticks


def test_a_rate_without_whole_ticks_is_refused():
    with pytest.raises(ValueError, match="not a whole number of ticks"):
        time.frame_ticks((2997, 100))


@pytest.mark.parametrize("rate", time.RATES)
def test_pieces_add_up_to_the_whole(rate):
    """The samples of any pieces make exactly the samples of all their frames together."""
    order = random.Random(5)
    frame = samples = 0
    for _ in range(2000):
        end = frame + order.randint(1, 40)
        samples += time.frame_to_sample(end, rate) - time.frame_to_sample(frame, rate)
        frame = end
    assert samples == time.frame_to_sample(frame, rate)
    assert abs(samples - Fraction(frame * 48000 * rate[1], rate[0])) <= Fraction(1, 2)


@pytest.mark.parametrize("base", [90000, 15360, 1000, 30000, 12800])
def test_a_stamp_rounded_up_finds_its_own_frame(base):
    """The frame on the screen at its own stamp is that frame, whatever the time base."""
    order = random.Random(11)
    stamps, now = [], 0
    for _ in range(20000):
        now += order.randint(max(1, base // 120), base // 20)
        stamps.append(Fraction(now, base))
    ticks = [time.ticks_up(stamp) for stamp in stamps]
    for number, tick in enumerate(ticks):
        assert bisect_right(stamps, time.ticks_to_seconds(tick)) - 1 == number


def test_a_half_goes_up_not_to_the_even_number():
    assert [time.half_up(Fraction(n, 2)) for n in (1, 3, 5, -1, -3)] == [1, 2, 3, 0, -1]


@pytest.mark.parametrize(
    ("text", "ticks"),
    [
        ("0", 0),
        ("62.5", 15_000_000),
        ("1:02.5", 15_000_000),
        ("0:01:02.5", 15_000_000),
        ("15000000t", 15_000_000),
        ("0.001", 240),
        ("1:00:00", 3600 * 240_000),
        ("0.0333666666", 8008),
    ],
)
def test_a_clock_is_read_exactly(text, ticks):
    assert time.parse_clock(text) == ticks


@pytest.mark.parametrize("text", ["", "-1", "1:2:3:4", "ten", "1e3", "1.t", "1:", "\u0661"])
def test_a_wrong_clock_is_refused(text):
    with pytest.raises(ValueError, match="expected seconds"):
        time.parse_clock(text)


def test_the_nearest_rate():
    for value, rate in (
        (Fraction(2997, 100), (30000, 1001)),
        (Fraction(2998, 100), (30000, 1001)),
        (Fraction(30), (30, 1)),
        (Fraction(23976, 1000), (24000, 1001)),
        (Fraction(59), (60000, 1001)),
    ):
        assert time.nearest_rate(value) == rate


def test_a_clock_for_people():
    assert time.format_clock(15_000_000) == "0:01:02.500"
    assert time.format_clock(3601 * 240_000 + 8008) == "1:00:01.033"
