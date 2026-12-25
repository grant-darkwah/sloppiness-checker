"""Stop with the steps to fix it when Python is too old or a package is missing.

This file has to work on old versions of Python too, so it uses nothing recent and imports nothing of ours.
"""

import importlib.util
import sys
from pathlib import Path

OLDEST = (3, 11)
PACKAGES = {"sqlglot": "sqlglot", "yaml": "PyYAML"}  # the name to import, and the name to install
ROOT = Path(__file__).resolve().parents[4]


def problem(version, found):
    """What's missing, or nothing. `found` tells whether a package can be imported."""
    if tuple(version[:2]) < OLDEST:
        return f"Python {OLDEST[0]}.{OLDEST[1]} or later, and this is {version[0]}.{version[1]}"
    missing = [name for module, name in PACKAGES.items() if not found(module)]
    return f"{' and '.join(missing)}, which this Python doesn't have" if missing else ""


def steps(root=ROOT):
    listed = root / "requirements.txt"
    wanted = f'-r "{listed}"' if listed.is_file() else " ".join(PACKAGES.values())
    return (
        f"To set it up, use Python {OLDEST[0]}.{OLDEST[1]} or later and run:\n"
        f'  python3 -m venv "{root}/.venv"\n'
        f'  "{root}/.venv/bin/python" -m pip install {wanted}\n'
        "On Ubuntu or Debian, the first one may ask you to install python3-venv."
    )


def installed(module):
    """Whether it can be imported. A folder that an uninstall left behind is found too, but holds no code."""
    found = importlib.util.find_spec(module)
    return found is not None and found.origin is not None


def stop_if_missing():
    lacking = problem(sys.version_info, installed)
    if lacking:
        print(f"hygiene: the checker needs {lacking}.\n{steps()}", file=sys.stderr)
        sys.exit(2)
