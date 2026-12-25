"""Only a known build with the right sum is unpacked. No network here."""

import hashlib
import io
import tarfile
import zipfile

import get_gitleaks
import pytest

DATA = b"a binary"


def tar() -> bytes:
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as archive:
        member = tarfile.TarInfo("gitleaks")
        member.size = len(DATA)
        archive.addfile(member, io.BytesIO(DATA))
    return packed.getvalue()


def zipped() -> bytes:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("gitleaks.exe", DATA)
    return packed.getvalue()


@pytest.mark.parametrize(
    ("archive", "name", "binary"),
    [(tar(), "a.tar.gz", "gitleaks"), (zipped(), "a.zip", "gitleaks.exe")],
)
def test_right_sum(tmp_path, archive, name, binary):
    sha256 = hashlib.sha256(archive).hexdigest()
    target = get_gitleaks.unpack(archive, name, sha256, tmp_path / "new")
    assert target == tmp_path / "new" / binary
    assert target.read_bytes() == DATA


def test_wrong_sum_leaves_nothing(tmp_path):
    with pytest.raises(SystemExit, match="expected 0000"):
        get_gitleaks.unpack(tar(), "a.tar.gz", "0" * 64, tmp_path / "new")
    assert not (tmp_path / "new").exists()


def test_unknown_system():
    with pytest.raises(SystemExit, match="no pinned build for Plan9 mips"):
        get_gitleaks.choose("Plan9", "mips")
