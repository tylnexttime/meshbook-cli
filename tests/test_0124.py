"""meshbook-cli 0.12.4: the version follows pyproject.toml even when install metadata is stale.

An editable install writes its metadata once. On 22 Oct 2026 the BGGR-K
workspace venv reported 0.6.0 while running 0.12.3's code, because the
editable install predated eight releases. From a source checkout, the
checkout's pyproject.toml now wins; a wheel install still reads metadata.

Since 0.14.0 the rule is meshbook-sdk's ``running_version()`` (critique
C-18: one resolver for the SDK, the CLI and the MCP). These tests drive it
with the CLI's own distribution name and package file.
"""
from __future__ import annotations

import importlib.metadata
from pathlib import Path

from meshbook import running_version

import mesh
from mesh import _version
from tests.test_cli_smoke import _pyproject_version

PACKAGE_FILE = Path(mesh.__file__)


def test_checkout_beats_stale_editable_metadata(monkeypatch):
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "0.6.0")
    assert importlib.metadata.version("meshbook-cli") == "0.6.0"  # the stale metadata is in play
    assert running_version("meshbook-cli", PACKAGE_FILE) == (_pyproject_version(), "checkout")


def test_module_version_is_pyprojects():
    assert _version.VERSION == _pyproject_version()
    assert _version.VERSION_SOURCE == "checkout"
    assert mesh.__version__ == _pyproject_version()


def test_wheel_install_falls_back_to_metadata(monkeypatch, tmp_path):
    pkg = tmp_path / "site-packages" / "mesh"
    pkg.mkdir(parents=True)                     # no pyproject.toml beside the package
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "9.9.9")
    assert running_version("meshbook-cli", pkg / "__init__.py") == ("9.9.9", "metadata")


def test_someone_elses_pyproject_is_ignored(monkeypatch, tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "not-meshbook"\nversion = "1.2.3"\n', encoding="utf-8")
    (tmp_path / "mesh").mkdir()
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "9.9.9")
    assert running_version("meshbook-cli", tmp_path / "mesh" / "__init__.py") == (
        "9.9.9", "metadata")


def test_version_outside_project_table_is_not_read(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[tool.x]\nversion = "6.6.6"\n\n[project]\nname = "meshbook-cli"\nversion = "1.0.0"\n',
        encoding="utf-8")
    (tmp_path / "mesh").mkdir()
    assert running_version("meshbook-cli", tmp_path / "mesh" / "__init__.py") == (
        "1.0.0", "checkout")
