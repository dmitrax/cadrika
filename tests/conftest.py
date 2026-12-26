import pytest

from cadrika.platform.tools import find_tools


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """Each test has its own machine, but the ffmpeg of this one.

    Without ffmpeg the tests fail: a skipped render test looks like a passed one.
    """
    monkeypatch.setenv("CADRIKA_FFMPEG", str(find_tools().ffmpeg.parent))
    monkeypatch.setenv("CADRIKA_HOME", str(tmp_path / "home"))
