"""The CLI's version: pyproject.toml's, never a literal.

pyproject.toml is the single source. A hardcoded string sat at "0.6.0"
through two releases (DEV-DEBT §92), and the old test only checked the
string's SHAPE, which is how a stale 0.1.0 install passed it: the guarding
test now compares against pyproject.toml itself.

Installed package metadata is the source for a normal (wheel) install. From a
source checkout, which includes every editable install, pyproject.toml beside
the package wins. An editable install's metadata is written once, at install
time, and never follows a version bump: on 22 Oct 2026 the BGGR-K workspace
venv still reported 0.6.0 while running 0.12.3's code.

Since 0.14.0 the rule itself is meshbook-sdk's ``running_version()``
(critique C-18: one resolver for the SDK, the CLI and the MCP, instead of
three copies). ``VERSION_SOURCE`` says which answered: ``checkout``,
``metadata`` or ``unknown``. The preflight has run before this module is
imported, so the SDK is there.
"""
from __future__ import annotations

from pathlib import Path

from meshbook import running_version

_PACKAGE_FILE = Path(__file__).resolve().parent / "__init__.py"

VERSION, VERSION_SOURCE = running_version("meshbook-cli", _PACKAGE_FILE)

__all__ = ["VERSION", "VERSION_SOURCE"]
