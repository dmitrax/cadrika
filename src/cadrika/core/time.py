"""Two units of time and every conversion between them.

A sheet counts whole frames at one rate (`out_*`). A source counts whole ticks of 1/240000 s
(`src_*`): a frame of every allowed rate, a sample at 48 kHz and a millisecond are whole
numbers of ticks. Fractions live only inside this module, floats nowhere.
"""

import re
from fractions import Fraction

TICKS = 240_000
SAMPLE_RATE = 48_000
TICKS_PER_SAMPLE = TICKS // SAMPLE_RATE

Rate = tuple[int, int]
RATES: tuple[Rate, ...] = (
    (24000, 1001),
    (24, 1),
    (25, 1),
    (30000, 1001),
    (30, 1),
    (50, 1),
    (60000, 1001),
    (60, 1),
)

CLOCK = re.compile(r"(?:(?:(\d+):)?(\d{1,2}):)?(\d+(?:\.\d+)?)", re.ASCII)


def half_up(value: Fraction) -> int:
    """Round to the nearest whole number, a half goes up. `round` would go to the even one."""
    return (2 * value.numerator + value.denominator) // (2 * value.denominator)


def ticks_up(seconds: Fraction) -> int:
    """The time stamp of a frame in ticks, only ever rounded up.

    Rounded down or to the nearest, a stamp lands before the frame it belongs to, and the
    search for the last frame not later than it returns the frame before.
    """
    return -(-seconds.numerator * TICKS // seconds.denominator)


def frame_ticks(rate: Rate) -> int:
    ticks, rest = divmod(TICKS * rate[1], rate[0])
    if rest:
        raise ValueError(f"a frame at {rate[0]}/{rate[1]} is not a whole number of ticks")
    return ticks


def nearest_rate(rate: Fraction) -> Rate:
    """The grid for a file at any other rate: one that keeps every frame evenly, when there is
    one (15 goes on 30, 120 on 60), or else the nearest."""
    for times in (1, 2, 3, 4, 5):
        for allowed in RATES:
            for even in (rate * times, rate / times):
                if abs(Fraction(*allowed) / even - 1) < Fraction(1, 5000):
                    return allowed
    return min(RATES, key=lambda allowed: abs(Fraction(*allowed) - rate))


def timescale(rate: Rate) -> int:
    """Units of a second for the picture in a file, a whole number of them in each frame. One
    unit a frame would be too coarse for 30/1."""
    return rate[0] if rate[1] > 1 else rate[0] * 1000


def frame_to_sample(frame: int, rate: Rate) -> int:
    """The edge of a frame on the 48 kHz grid.

    The length of a piece is the difference of two such edges, never a rounded length: the
    error of one piece then goes into its neighbour instead of adding up.
    """
    return half_up(Fraction(frame * SAMPLE_RATE * rate[1], rate[0]))


def ticks_to_sample(ticks: int) -> int:
    return half_up(Fraction(ticks, TICKS_PER_SAMPLE))


def ticks_to_seconds(ticks: int) -> Fraction:
    return Fraction(ticks, TICKS)


def parse_clock(text: str) -> int:
    """`62.5`, `1:02.5`, `0:01:02.5` or `15000000t` to ticks, exactly or half up."""
    if re.fullmatch(r"[0-9]+t", text):
        return int(text[:-1])
    match = CLOCK.fullmatch(text)
    if match is None:
        raise ValueError("expected seconds (62.5), a clock (1:02.5) or ticks (15000000t)")
    hours, minutes, seconds = match.groups()
    total = int(hours or 0) * 3600 + int(minutes or 0) * 60 + Fraction(seconds)
    return half_up(total * TICKS)


def format_clock(ticks: int) -> str:
    """For people: to a millisecond."""
    millis = half_up(Fraction(ticks * 1000, TICKS))
    minutes, millis = divmod(millis, 60_000)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{millis // 1000:02}.{millis % 1000:03}"
