"""Who may import whom, and where the operating system may be asked about.

A rule that never refused anything proves nothing, so each one has samples it must refuse.
"""

import ast
from pathlib import Path

import pytest

import cadrika

ROOT = Path(cadrika.__file__).parent
MODULES = {
    *("core", "platform", "ffmpeg", "store", "jobs", "media", "montage", "render", "service"),
    *("speech", "adapters"),
}
ALLOWED = {
    "core": set(),
    "platform": {"core"},
    "ffmpeg": {"core", "platform"},
    "store": {"core", "platform"},
    "jobs": {"core", "platform"},
    "media": {"core", "platform", "ffmpeg"},
    "speech": {"core", "platform"},
    "montage": {"core", "platform"},
    "render": {"core", "platform", "ffmpeg"},
    "service": {"core", "store", "jobs"},
    "adapters": {"service"},
    "app": MODULES,
}
# What only `platform/` may use: one system's own modules, and starting programs.
SYSTEM_MODULES = {
    *("ctypes", "fcntl", "grp", "msvcrt", "multiprocessing", "platform", "posix", "pwd"),
    *("resource", "signal", "subprocess", "termios", "winreg"),
}
SYSTEM_NAMES = {
    *("sys.platform", "sys.getwindowsversion", "os.name", "os.uname", "os.fork", "os.kill"),
    *("os.killpg", "os.system", "os.popen", "os.startfile"),
}


def imported(tree: ast.AST, package: str) -> list[str]:
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                names.append(f"relative import in {package}")
            else:
                names += [f"{node.module}.{alias.name}" for alias in node.names]
    return names


def layer_findings(package: str, source: str) -> list[str]:
    findings = []
    if package not in ALLOWED:
        return [f"{package} is not in the table of layers"]
    for name in imported(ast.parse(source), package):
        parts = name.split(".")
        if name.startswith("relative"):
            findings.append(name)
        elif parts[0] == "cadrika":
            target = parts[1] if len(parts) > 1 else "cadrika"
            if target != package and target not in ALLOWED[package]:
                findings.append(f"{package} imports {target}")
    return findings


def system_findings(package: str, source: str) -> list[str]:
    if package == "platform":
        return []
    tree = ast.parse(source)
    findings = []
    for name in imported(tree, package):
        if name.split(".")[0] in SYSTEM_MODULES or name in SYSTEM_NAMES:
            findings.append(name)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            name = f"{node.value.id}.{node.attr}"
            if name in SYSTEM_NAMES:
                findings.append(name)
    return findings


def files() -> list[tuple[str, Path]]:
    found = []
    for path in sorted(ROOT.rglob("*.py")):
        parts = path.relative_to(ROOT).parts
        if parts != ("__init__.py",):
            found.append((parts[0].removesuffix(".py"), path))
    return found


def test_every_file_keeps_the_rules():
    findings = []
    for package, path in files():
        source = path.read_text(encoding="utf-8")
        for finding in layer_findings(package, source) + system_findings(package, source):
            findings.append(f"{path.relative_to(ROOT)}: {finding}")
    assert findings == []
    assert {package for package, _path in files()} == set(ALLOWED)


@pytest.mark.parametrize(
    ("package", "source"),
    [
        ("core", "from cadrika.platform import paths"),
        ("core", "import cadrika.store.folder"),
        ("render", "from cadrika.media import library"),
        ("service", "from cadrika.render import sheets"),
        ("adapters", "from cadrika.core.errors import CadrikaError"),
        ("adapters", "def late():\n    from cadrika.store import folder"),
        ("media", "from . import library"),
        ("newcomer", "import json"),
    ],
)
def test_a_wrong_import_is_refused(package, source):
    assert layer_findings(package, source)


@pytest.mark.parametrize(
    "source",
    [
        "import sys\nif sys.platform == 'win32': pass",
        "from sys import platform",
        "import os\nwindows = os.name == 'nt'",
        "from os import name",
        "import platform",
        "import subprocess",
        "from subprocess import run",
        "try:\n    import fcntl\nexcept ImportError:\n    import msvcrt",
        "import os\nos.kill(1, 9)",
    ],
)
def test_asking_about_the_system_is_refused(source):
    assert system_findings("render", source)
    assert not system_findings("platform", source)
