"""Getnet multi-agent support orchestrator.

The interpreter check is deliberate: this package uses `X | Y` annotations at runtime
(Pydantic models), so an old Python would fail later with a confusing TypeError.
"""

from __future__ import annotations

import sys

# The block is dead code on a supported interpreter, which is the point: it only fires where the
# package cannot even be analysed by ruff (an older Python), so UP036 does not apply.
if sys.version_info < (3, 11):  # pragma: no cover  # noqa: UP036
    current = ".".join(str(part) for part in sys.version_info[:3])
    raise RuntimeError(
        f"getnet-multiagent-orchestrator requires Python 3.11+ (recommended 3.12); running {current}. "
        "Recreate the virtualenv with a newer interpreter, e.g. "
        "`python3.12 -m venv .venv && source .venv/bin/activate`, or use `docker compose up --build`."
    )

__version__ = "0.1.0"
