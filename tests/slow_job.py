"""A job that never ends by itself, and a worker of its own to do it: `python slow_job.py`."""

from cadrika.core.tools import Arguments, Module, Tool
from cadrika.ffmpeg.run import Monitor, ffmpeg
from cadrika.service import Service


class Slow(Arguments):
    pass


def slow(context, _asked):
    picture = "color=black:s=128x32:r=30"
    monitor = Monitor(lambda frame: context.progress(frame, 0), context.cancelled, context.started)
    ffmpeg(["-re", "-f", "lavfi", "-i", picture, "-f", "null", "-"], monitor=monitor)
    return {}


MODULE = Module("slow", (Tool("slow.run", "Run until stopped", "job", Slow, slow),))


if __name__ == "__main__":
    for _job in Service([MODULE]).work(until_empty=True):
        pass
