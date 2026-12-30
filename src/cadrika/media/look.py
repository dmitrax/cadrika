"""Pictures of a recording as it came, to find out who is where before a scene is made."""

from fractions import Fraction

from pydantic import Field

from cadrika.core import time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import recording_length
from cadrika.core.sheets import only
from cadrika.core.tools import Arguments, Clock, JobContext, Module, Tool
from cadrika.ffmpeg.run import Monitor, ffmpeg, seconds
from cadrika.media.library import source
from cadrika.platform.files import replacing

# Wider than this a picture is made smaller by those who look at it, and nobody says so.
WIDEST = 1568


class Look(Arguments):
    at: list[Clock] = Field(min_length=1, max_length=12)
    """times in the recording, no more than 12 at once"""
    recording: str | None = None
    """may be left out when there is only one"""


def look(context: JobContext, arguments: Look) -> dict:
    project, monitor = context.project(), Monitor.of(context)
    recording = only(project.recordings, arguments.recording, "recording")
    if len(recording.members) > 1 or recording.members[0].src_offset:
        raise CadrikaError("one_file", "only a recording of one file can be looked at so far")
    media = project.media[recording.members[0].media_id]
    length, frame = recording_length(project, recording), time.frame_ticks(media.grid.rate)
    moments = [time.parse_clock(text) for text in arguments.at]
    if late := [text for text, at in zip(arguments.at, moments, strict=True) if at >= length]:
        raise CadrikaError(
            "outside",
            f"the recording ends at {time.format_clock(length)}",
            details=[{"at": text} for text in late],
        )
    video = source(media, context.folder, monitor).video
    folder = context.folder / "review" / "source"
    folder.mkdir(parents=True, exist_ok=True)
    pictures = []
    for done, moment in enumerate(moments, 1):
        number = min(moment // frame, length // frame - 1)
        # Half a frame early: the first frame not before that is the one that is meant.
        start = max(Fraction(0), Fraction((2 * number - 1) * frame, 2 * time.TICKS))
        target = folder / f"{media.id}-{number:07}.jpg"
        if not target.exists():
            with replacing(target) as temporary:
                ffmpeg(
                    [
                        *("-ss", seconds(start), "-i", video, "-map", "0:V:0"),
                        *("-vf", f"scale='min({WIDEST},iw)':-2", "-frames:v", "1"),
                        *("-update", "1", "-q:v", "3", temporary),
                    ],
                    monitor=monitor,
                )
        pictures.append({"src": time.format_clock(number * frame), "file": str(target)})
        context.progress(done, len(moments))
    return {
        "pictures": pictures,
        "source_size": [media.video.width, media.video.height],
        # Boxes of masks and windows are in pixels of the source, not of these pictures.
        "times_smaller": round(max(1.0, media.video.width / WIDEST), 4),
    }


MODULE = Module(
    "look",
    (Tool("media.look", "Pictures of a recording at given times", "job", Look, look),),
)
