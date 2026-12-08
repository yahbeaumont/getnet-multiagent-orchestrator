"""Fail fast when the interpreter is older than the project supports.

Without this guard, `pip install -e ".[dev]"` on an old interpreter spends minutes
backtracking through every dependency version before giving up, which looks like a hang.

Usage:
    python scripts/check_python.py        # exits 1 with instructions when unsupported
"""

from __future__ import annotations

import sys

MINIMUM = (3, 11)
RECOMMENDED = "3.12"


def main() -> int:
    version = sys.version_info[:2]
    if version >= MINIMUM:
        print(f"Python {sys.version.split()[0]} OK (>= {MINIMUM[0]}.{MINIMUM[1]})")
        return 0
    current = f"{version[0]}.{version[1]}"
    print(
        f"This project needs Python {MINIMUM[0]}.{MINIMUM[1]}+ (recommended {RECOMMENDED}); "
        f"you are running {current}.\n\n"
        "pip would keep resolving dependencies for minutes on this interpreter, so the install is "
        "stopped here.\n\n"
        "Fix it with one of:\n"
        f"  macOS (Homebrew):  brew install python@{RECOMMENDED} && "
        f"rm -rf .venv && python{RECOMMENDED} -m venv .venv && source .venv/bin/activate\n"
        "  pyenv:             pyenv install 3.12 && pyenv local 3.12\n"
        "  uv (any OS):       uv venv --python 3.12 .venv && source .venv/bin/activate\n"
        "  Docker (no local Python needed): docker compose up --build\n",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
