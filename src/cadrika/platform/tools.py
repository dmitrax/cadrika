"""Which ffmpeg the engine runs: installed from the manifest, checked, never guessed.

`CADRIKA_FFMPEG` names another one on purpose: `system` for what is on PATH, or a folder.
"""

import functools
import os
import platform
import shutil
import tarfile
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from cadrika.core.errors import CadrikaError
from cadrika.platform import download, paths, process
from cadrika.platform.manifest import BUILDS, Archive, Build

CLIENT = "ffmpeg-installer/1.0"
FROM_FOLDER = "install from a folder with the archives: ffmpeg.install --source DIR"
INSTALL = "run ffmpeg.install"


@dataclass(frozen=True)
class Tools:
    ffmpeg: Path
    ffprobe: Path
    build: str


def pinned_build() -> Build:
    system, machine = platform.system(), platform.machine()
    if (system, machine) not in BUILDS:
        raise CadrikaError(
            "no_build",
            f"no pinned ffmpeg for {system} {machine}",
            hint="set CADRIKA_FFMPEG to `system` or to a folder with ffmpeg and ffprobe",
        )
    return BUILDS[system, machine]


def _folder(build: Build) -> Path:
    return paths.data_dir() / "ffmpeg" / build.name


def find_tools() -> Tools:
    """The programs themselves. `checked_tools` also asks what they can do."""
    chosen = os.environ.get("CADRIKA_FFMPEG", "")
    if chosen == "system":
        where = None
    elif chosen:
        where = chosen
    else:
        where = str(_folder(pinned_build()))
    found = [shutil.which(name, path=where) for name in ("ffmpeg", "ffprobe")]
    if None in found:
        raise CadrikaError(
            "ffmpeg_missing", f"no ffmpeg and ffprobe in {where or 'PATH'}", hint=INSTALL
        )
    ffmpeg, ffprobe = (Path(path).absolute() for path in found)
    return Tools(ffmpeg, ffprobe, _version(ffmpeg, ffmpeg.stat().st_mtime_ns))


@functools.cache
def _version(ffmpeg: Path, _changed: int) -> str:
    """The whole answer, not the number alone: it goes into the key of every cached segment."""
    done = process.run([ffmpeg, "-version"])
    if done.code:
        raise CadrikaError("ffmpeg_broken", f"{ffmpeg} does not start: {done.err[-1000:]}")
    return done.out.decode("utf-8", "replace").strip()


def missing_abilities(tools: Tools) -> list[str]:
    """What the engine needs and this ffmpeg has not."""

    def names(option: str) -> set[str]:
        lines = process.run([tools.ffmpeg, "-hide_banner", option]).out.decode().splitlines()
        return {line.split()[1] for line in lines if len(line.split()) > 1}

    encoders = {"libx264", "aac", "pcm_s16le"}
    build = BUILDS.get((platform.system(), platform.machine()))
    if build and build.hardware_encoder:
        encoders.add(build.hardware_encoder)
    missing = [f"filter {name}" for name in {"ass", "subtitles", "drawtext"} - names("-filters")]
    missing += [f"encoder {name}" for name in encoders - names("-encoders")]
    with tempfile.TemporaryDirectory(prefix="cadrika-") as folder:
        graph = Path(folder) / "graph"
        graph.write_text("color=s=16x16:d=0.1[v]", encoding="utf-8")
        command = [tools.ffmpeg, "-v", "error", "-/filter_complex", graph]
        if process.run([*command, "-map", "[v]", "-f", "null", "-"]).code:
            missing.append("a filter graph read from a file")
    return sorted(missing)


@functools.cache
def _check(tools: Tools) -> None:
    if missing := missing_abilities(tools):
        raise CadrikaError(
            "ffmpeg_unfit", f"{tools.ffmpeg} lacks: {', '.join(missing)}", hint=INSTALL
        )


def checked_tools() -> Tools:
    tools = find_tools()
    _check(tools)
    return tools


def _unpack(archive: Archive, packed: Path, folder: Path) -> None:
    """The named binaries and nothing else, so no path inside an archive is ever trusted."""
    wanted = set(archive.binaries)
    if zipfile.is_zipfile(packed):
        with zipfile.ZipFile(packed) as opened:
            for member in opened.infolist():
                name = PurePosixPath(member.filename).name
                if name in wanted and not member.is_dir():
                    with opened.open(member) as data, open(folder / name, "wb") as file:
                        shutil.copyfileobj(data, file, 1 << 20)
                    wanted.discard(name)
    else:
        with tarfile.open(packed) as opened:
            for member in opened:
                name = PurePosixPath(member.name).name
                if name in wanted and member.isfile():
                    data = opened.extractfile(member)
                    with open(folder / name, "wb") as file:
                        shutil.copyfileobj(data, file, 1 << 20)
                    wanted.discard(name)
    if wanted:
        raise CadrikaError("bad_archive", f"{packed.name} has no {', '.join(sorted(wanted))}")
    for name in archive.binaries:
        (folder / name).chmod(0o755)


def install(source: Path | None = None) -> Tools:
    """Put the pinned build in its place: from the vendor, or from a folder with the archives."""
    build = pinned_build()
    target = _folder(build)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".new-", dir=target.parent) as temporary:
        folder = Path(temporary)
        ready = folder / "ready"
        ready.mkdir()
        for number, archive in enumerate(build.archives):
            if source is not None:
                packed = download.find_copy(source, archive.url, archive.size, archive.sha256)
            else:
                packed = folder / f"archive-{number}"
                download.fetch(archive.url, packed, CLIENT, FROM_FOLDER)
                download.require_sum(packed, archive.url, archive.sha256)
            _unpack(archive, packed, ready)
        suffix = ".exe" if platform.system() == "Windows" else ""
        tools = Tools(ready / f"ffmpeg{suffix}", ready / f"ffprobe{suffix}", build.name)
        if missing := missing_abilities(tools):
            raise CadrikaError("ffmpeg_unfit", f"{build.name} lacks: {', '.join(missing)}")
        if target.exists():
            os.replace(target, folder / "old")
        os.replace(ready, target)
    return find_tools()
