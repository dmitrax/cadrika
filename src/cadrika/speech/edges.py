"""Where a word is heard. The recogniser tells when it gave a word out, which is another time.

Both edges of the gap between two neighbours move to the silence in it, or to its quietest
place when there is none. The numbers were fixed before they were checked by ear, on 37 words:
22 of 100 edges are off by more than 80 ms, half as many beside a pause.
"""

import wave
from pathlib import Path

import numpy as np

from cadrika.core import time

HOP_MS, HOPS_IN_WINDOW = 5, 4
HOP = time.TICKS * HOP_MS // 1000
# From the floor of the recording towards the level of speech, in dB.
QUIET = 0.35
# How far from the first and the last word their silence is looked for.
REACH = 500 // HOP_MS


def envelope(path: Path) -> np.ndarray:
    """dB in windows of 20 ms, every 5 ms. The value `k` is centred at `k + 2` hops."""
    energy = [np.zeros(0)]
    with wave.open(str(path), "rb") as sound:
        size = sound.getframerate() * HOP_MS // 1000
        while data := sound.readframes(size * 100_000):
            samples = np.frombuffer(data, dtype="<i2").astype(np.float64) / 32768
            energy.append(np.mean(samples[: len(samples) // size * size].reshape(-1, size) ** 2, 1))
    hops = np.concatenate(energy)
    if len(hops) < HOPS_IN_WINDOW:
        return np.zeros(0)
    return 10 * np.log10(
        np.convolve(hops, np.full(HOPS_IN_WINDOW, 1 / HOPS_IN_WINDOW), "valid") + 1e-10
    )


def heard(raw: list[tuple[int, int]], levels: np.ndarray) -> list[tuple[int, int]]:
    """The edges of words given in ticks, in their order."""
    if not raw or not len(levels):
        return raw
    floor, speech = np.percentile(levels, [10, 80])
    quiet = floor + QUIET * (speech - floor)
    top, half = len(levels) - 1, HOPS_IN_WINDOW // 2
    place = [tuple(min(max(round(edge / HOP) - half, 0), top) for edge in word) for word in raw]
    found = [list(word) for word in place]
    for number in range(len(place) + 1):
        left = place[number - 1] if number else None
        right = place[number] if number < len(place) else None
        first = max(left[1], left[0] + 4) if left else max(0, right[0] - REACH)
        last = min(right[0], max(right[1] - 2, right[0] + 4)) if right else left[1] + REACH
        first = min(first, top)
        last = min(max(last, first + 2), top + 1)
        start = end = first + int(levels[first : max(last, first + 1)].argmin())
        if levels[start] < quiet:
            while start > first and levels[start - 1] < quiet:
                start -= 1
            while end < last - 1 and levels[end + 1] < quiet:
                end += 1
        if left:
            found[number - 1][1] = start
        if right:
            found[number][0] = end
    return [
        ((start + half) * HOP, (max(end, start + HOPS_IN_WINDOW) + half) * HOP)
        for start, end in found
    ]
