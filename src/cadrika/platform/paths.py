"""Where this machine keeps what is not in a project. All of it can be deleted and rebuilt."""

import os
import sys
from pathlib import Path


def _root(kind: str) -> Path:
    if override := os.environ.get("CADRIKA_HOME"):
        return Path(override) / kind
    home = Path.home()
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
        return local / "cadrika" / kind
    if sys.platform == "darwin":
        parent = "Caches" if kind == "cache" else "Application Support"
        return home / "Library" / parent / "cadrika" / kind
    variable, default = {
        "cache": ("XDG_CACHE_HOME", ".cache"),
        "data": ("XDG_DATA_HOME", ".local/share"),
        "state": ("XDG_STATE_HOME", ".local/state"),
    }[kind]
    return Path(os.environ.get(variable) or home / default) / "cadrika"


def cache_dir() -> Path:
    """Derived media and rendered segments."""
    return _root("cache")


def data_dir() -> Path:
    """The installed ffmpeg, the models, and the look of the editor."""
    return _root("data")


def state_dir() -> Path:
    """The queue and the index of files."""
    return _root("state")


def program() -> str:
    """How this very program is called from any folder: it is seldom on the search path."""
    started = Path(sys.argv[0])
    return str(started.absolute()) if started.stem == "cadrika" else "cadrika"
