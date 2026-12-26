"""The ffmpeg builds the engine is measured with. An update is a new row and a new measurement.

BtbN keeps its month-end builds for about two years and the daily ones for two weeks, so only
a month-end build may stand here. The sums were taken from the vendors on 2026-12-21.
"""

from dataclasses import dataclass

BTBN = "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45"
RIEDL = "https://ffmpeg.martin-riedl.de/download/macos/arm64/1795207104_9.1"


@dataclass(frozen=True)
class Archive:
    url: str
    size: int
    sha256: str
    binaries: tuple[str, ...]


@dataclass(frozen=True)
class Build:
    name: str
    archives: tuple[Archive, ...]
    hardware_encoder: str | None


BUILDS = {
    ("Linux", "x86_64"): Build(
        "btbn-n9.1-7-2026-11-30",
        (
            Archive(
                f"{BTBN}/ffmpeg-n9.1-7-gb19b76de55-linux64-gpl-9.1.tar.xz",
                64_532_092,
                "1baa4ab43583a6c9882e7c7e61ed3bf16f8f09254c9a4265d616c30fe1fdf173",
                ("ffmpeg", "ffprobe"),
            ),
        ),
        "h264_vaapi",
    ),
    ("Windows", "AMD64"): Build(
        "btbn-n9.1-7-2026-11-30",
        (
            Archive(
                f"{BTBN}/ffmpeg-n9.1-7-gb19b76de55-win64-gpl-9.1.zip",
                204_967_991,
                "9eed0a1d7afe36f2ecb44c03104a545c62ef87cc017f7d862ea18bffe0204a14",
                ("ffmpeg.exe", "ffprobe.exe"),
            ),
        ),
        None,
    ),
    ("Darwin", "arm64"): Build(
        "riedl-9.1-1795207104",
        (
            Archive(
                f"{RIEDL}/ffmpeg.zip",
                28_623_086,
                "1f66e9a690a7f1c9e60b012379f8869c11818d1797f45b21dbb2f2564ba61ae1",
                ("ffmpeg",),
            ),
            Archive(
                f"{RIEDL}/ffprobe.zip",
                28_541_295,
                "6ef2df5f575042923a28537ab37adf936f28bf3e7b85de23a1447ed447ec1dbd",
                ("ffprobe",),
            ),
        ),
        "h264_videotoolbox",
    ),
}
