"""Check that the meshbook SDK is importable BEFORE any module needs it.

Every command module imports ``meshbook`` at import time, so an interpreter
without the SDK (a stale venv, an editable install whose dependencies were
never re-resolved) used to die with a bare ``ModuleNotFoundError`` traceback
from ``mesh/cli.py``, before ``main()`` could turn anything into an exit code.
A scheduled poster that hit it on 19 and 21 Oct 2026 simply went quiet, and a
quiet poster reads like a quiet day.

This runs first (from ``mesh/__init__.py``) and turns that into one named
state: ``MESHBOOK_SDK_MISSING`` on stderr, error code ``missing_dependency``
and exit 3, the CLI's existing "a dependency is not installed" code, the same
way under ``--json``. It also names an SDK that is present but too old, which
otherwise fails on a ``from meshbook import <name>`` further down, or newer
than the supported range (0.14.0).
"""
from __future__ import annotations

import json
import re
import sys

#: Keep in step with the ``meshbook-sdk`` range in pyproject.toml (a test checks).
MIN_SDK = (0, 4, 5)
#: The first SDK version this CLI does NOT support (the range's upper bound).
MAX_SDK = (0, 5)
EXIT_SDK_MISSING = 3
STATE = "MESHBOOK_SDK_MISSING"

#: What 0.14.0 calls in meshbook-sdk 0.4.4, by its capability names
#: (``meshbook.FEATURES``). Checked INSTEAD of the version number when the
#: SDK publishes them: an editable SDK installed at 0.4.2 and pulled to
#: 0.4.4 reported 0.4.2 from stale install metadata, and 0.13.0's preflight
#: refused a perfectly good SDK with exit 3 (critique C-18). 0.14.2 adds
#: ``dm_mark_read`` (meshbook-sdk 0.4.5, for ``mesh dm mark-read``).
NEEDED_FEATURES = frozenset({
    "vocab", "mesh_info", "write_evidence", "partial_write", "before_cursor_hint",
    "event_defaults", "times", "credential_status", "drop_bearer", "running_version",
    "contacts_company", "error_details", "dm_mark_read",
})


def _version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", text)[:3])


def sdk_problem() -> str | None:
    """None if a usable SDK imports; otherwise one sentence saying what is wrong.

    The SDK's own ``VERSION`` (since 0.4.4 read from its checkout first, so
    an editable install says what is RUNNING) is checked against both ends
    of the supported range, and ``FEATURES`` must name everything this CLI
    calls. A version below the floor that nonetheless has every feature is
    accepted (stale metadata on an SDK too old to resolve its own version)."""
    try:
        import meshbook
    except ImportError as e:
        if e.name and e.name.split(".")[0] != "meshbook":
            raise  # the SDK itself is present but one of ITS imports failed: show that
        return "the meshbook SDK (package meshbook-sdk) is not installed for this interpreter"
    found = str(getattr(meshbook, "VERSION", getattr(meshbook, "__version__", "")))
    features = getattr(meshbook, "FEATURES", None)
    need = ".".join(map(str, MIN_SDK))
    top = ".".join(map(str, MAX_SDK))
    if found and _version_tuple(found)[:2] >= MAX_SDK:
        return (f"the meshbook SDK here is {found}, newer than this CLI supports "
                f"(meshbook-sdk>={need},<{top}); upgrade meshbook-cli, or install an SDK "
                "in that range")
    missing = sorted(NEEDED_FEATURES - set(features or ()))
    if not missing:
        return None
    if found and _version_tuple(found) < MIN_SDK:
        return f"the meshbook SDK here is {found}, older than the {need} this CLI needs"
    return (f"the meshbook SDK here ({found or 'unknown version'}) lacks what this CLI "
            f"needs ({', '.join(missing)}): it is older than {need} or a damaged install")


def require_sdk() -> None:
    problem = sdk_problem()
    if problem is None:
        return
    floor = ".".join(map(str, MIN_SDK))
    top = ".".join(map(str, MAX_SDK))
    fix = f'"{sys.executable}" -m pip install "meshbook-sdk>={floor},<{top}"'
    message = f"{STATE}: {problem} ({sys.executable})."
    if "--json" in sys.argv[1:]:
        print(json.dumps({"ok": False, "error": {
            "code": "missing_dependency", "state": STATE, "message": message,
            "hint": f"Install it into this interpreter:  {fix}",
            "status": None, "hintCode": None}}), file=sys.stderr)
    else:
        print(message, file=sys.stderr)
        print(f"  Install it into this interpreter:  {fix}", file=sys.stderr)
    raise SystemExit(EXIT_SDK_MISSING)
