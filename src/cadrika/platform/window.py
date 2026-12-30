"""A window for a page: of a browser that can show one without tabs and an address, or a tab."""

import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path


def _browsers() -> list[Path]:
    """The browsers that take `--app`, those a person is more likely to use first."""
    if sys.platform == "darwin":
        names = ("Google Chrome", "Chromium", "Brave Browser", "Microsoft Edge")
        folders = (Path("/Applications"), Path.home() / "Applications")
        return [
            folder / f"{name}.app/Contents/MacOS/{name}" for name in names for folder in folders
        ]
    if sys.platform == "win32":
        roots = [os.environ.get(name) for name in ("PROGRAMFILES", "PROGRAMFILES(X86)")]
        roots.append(os.environ.get("LOCALAPPDATA"))
        ways = ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe")
        return [Path(root) / way for way in ways for root in roots if root]
    names = ("google-chrome", "chromium", "brave-browser", "microsoft-edge")
    return [Path(found) for name in names if (found := shutil.which(name))]


def open_window(url: str) -> None:
    for browser in _browsers():
        if browser.is_file():
            # On its own: closing the program must not close the browser of its owner.
            apart = {} if sys.platform == "win32" else {"start_new_session": True}
            nothing = subprocess.DEVNULL
            subprocess.Popen(
                [str(browser), f"--app={url}"],
                **{"stdin": nothing, "stdout": nothing, "stderr": nothing},
                **apart,
            )
            return
    webbrowser.open(url)
