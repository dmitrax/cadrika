"""Only a build with the right sum is installed. The network is a local folder here."""

import hashlib
import http.server
import io
import tarfile
import threading
import zipfile

import pytest

from cadrika.core.errors import CadrikaError
from cadrika.platform import download, manifest, tools

NAMES = ("ffmpeg", "ffprobe")


def tar(names) -> bytes:
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:xz") as archive:
        for name in names:
            member = tarfile.TarInfo(name)
            member.size = len(name)
            archive.addfile(member, io.BytesIO(name.encode()))
    return packed.getvalue()


def zipped(names) -> bytes:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        for name in names:
            archive.writestr(name, name)
    return packed.getvalue()


@pytest.fixture
def pin(tmp_path, monkeypatch):
    """Pin a build of the given archives, served from a folder."""
    monkeypatch.delenv("CADRIKA_FFMPEG")
    monkeypatch.setattr(tools, "missing_abilities", lambda _tools: [])
    monkeypatch.setattr(tools, "find_tools", lambda: None)

    def pin(*archives, sha256=None):
        rows = []
        for number, (data, binaries) in enumerate(archives):
            path = tmp_path / f"archive-{number}"
            path.write_bytes(data)
            actual = hashlib.sha256(data).hexdigest()
            rows.append(manifest.Archive(path.as_uri(), len(data), sha256 or actual, binaries))
        build = manifest.Build("sample", tuple(rows), None)
        monkeypatch.setattr(tools, "pinned_build", lambda: build)
        return tmp_path / "home" / "data" / "ffmpeg"

    return pin


@pytest.mark.parametrize("pack", [tar, zipped])
def test_only_the_binaries_leave_the_archive(pin, pack):
    folder = pin((pack(["x/bin/ffmpeg", "x/bin/ffprobe", "../../evil", "x/LICENSE"]), NAMES))
    tools.install()
    assert [path.name for path in folder.iterdir()] == ["sample"]
    assert sorted(path.name for path in (folder / "sample").iterdir()) == list(NAMES)
    assert (folder / "sample" / "ffmpeg").read_bytes() == b"x/bin/ffmpeg"


def test_two_archives_and_a_second_install(pin):
    folder = pin((zipped(["ffmpeg"]), ("ffmpeg",)), (zipped(["ffprobe"]), ("ffprobe",)))
    tools.install()
    tools.install()
    assert [path.name for path in folder.iterdir()] == ["sample"]
    assert sorted(path.name for path in (folder / "sample").iterdir()) == list(NAMES)


def test_wrong_sum_leaves_nothing(pin):
    folder = pin((tar(NAMES), NAMES), sha256="0" * 64)
    with pytest.raises(CadrikaError, match="expected 0000") as caught:
        tools.install()
    assert caught.value.code == "wrong_sum"
    assert list(folder.iterdir()) == []


def test_archive_without_a_binary_leaves_nothing(pin):
    folder = pin((tar(["ffmpeg"]), NAMES))
    with pytest.raises(CadrikaError, match="has no ffprobe"):
        tools.install()
    assert list(folder.iterdir()) == []


def test_unfit_build_leaves_nothing(pin, monkeypatch):
    folder = pin((tar(NAMES), NAMES))
    monkeypatch.setattr(tools, "missing_abilities", lambda _tools: ["filter ass"])
    with pytest.raises(CadrikaError, match="lacks: filter ass"):
        tools.install()
    assert list(folder.iterdir()) == []


def test_from_a_folder_by_sum_whatever_the_name(pin, tmp_path):
    data = tar(NAMES)
    folder = pin((data, NAMES))
    kept = tmp_path / "kept"
    kept.mkdir()
    (kept / "other").write_bytes(b"0" * len(data))
    with pytest.raises(CadrikaError, match="no file in"):
        tools.install(kept)
    (kept / "renamed").write_bytes(data)
    tools.install(kept)
    assert (folder / "sample" / "ffprobe").exists()


def test_vendor_is_gone(pin, tmp_path):
    pin((tar(NAMES), NAMES))
    (tmp_path / "archive-0").unlink()
    with pytest.raises(CadrikaError) as caught:
        tools.install()
    assert caught.value.code == "download_failed"
    assert "--source" in caught.value.hint


@pytest.mark.parametrize(("status", "asked"), [(403, 1), (503, download.ATTEMPTS)])
def test_a_refusal_is_not_repeated(pin, monkeypatch, status, asked):
    names = []

    class Vendor(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            names.append(self.headers["User-Agent"])
            self.send_error(status)

        def log_message(self, *_args):
            pass

    pin()
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Vendor) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        archive = manifest.Archive(f"http://127.0.0.1:{server.server_port}/x", 1, "0", NAMES)
        build = manifest.Build("sample", (archive,), None)
        monkeypatch.setattr(tools, "pinned_build", lambda: build)
        with pytest.raises(CadrikaError) as caught:
            tools.install()
        server.shutdown()
    assert names == ["ffmpeg-installer/1.0"] * asked
    assert caught.value.retryable is (status == 503)


def test_every_build_is_whole():
    for build in manifest.BUILDS.values():
        names = [name.removesuffix(".exe") for item in build.archives for name in item.binaries]
        assert sorted(names) == list(NAMES)
        assert all(len(item.sha256) == 64 for item in build.archives)


def test_the_ffmpeg_of_these_tests_is_fit():
    assert tools.missing_abilities(tools.find_tools()) == []


def test_a_missing_ffmpeg_says_what_to_do(monkeypatch, tmp_path):
    monkeypatch.setenv("CADRIKA_FFMPEG", str(tmp_path))
    with pytest.raises(CadrikaError) as caught:
        tools.checked_tools()
    assert caught.value.code == "ffmpeg_missing"
    assert "ffmpeg.install" in caught.value.hint
