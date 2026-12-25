"""Every check that must pass before a push: the same command on a machine and in CI.

Usage: uv run --locked tools/gate.py

Exit: 0 when every check passed, 1 otherwise. Uncommitted files fail too: the checks read
the working tree, and a push publishes commits.
"""

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYTHON = sys.executable
CHECKS = {
    "lint": [PYTHON, "-m", "ruff", "check"],
    "format": [PYTHON, "-m", "ruff", "format", "--check"],
    "guard": [PYTHON, "tools/guard.py", "--all"],
    "tests": [PYTHON, "-m", "pytest", "-q", "-n", "4"],
}


def run(command: list[str]) -> tuple[int, bytes]:
    done = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return done.returncode, done.stdout


def committed() -> tuple[int, bytes]:
    code, output = run(["git", "status", "--porcelain"])
    return code or int(bool(output)), output


def main() -> int:
    with ThreadPoolExecutor() as pool:
        results = {"committed": pool.submit(committed)}
        results |= {name: pool.submit(run, command) for name, command in CHECKS.items()}
    failed = False
    for name, result in results.items():
        code, output = result.result()
        if code:
            failed = True
            # Bytes as they came: a console encoding must not hide a failure.
            sys.stdout.buffer.write(output)
        print(f"gate: {name}: {f'FAILED ({code})' if code else 'ok'}", flush=True)
    print(f"gate: {'FAILED' if failed else 'passed'}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
