"""Suite-wide guards for meshbook-cli.

1. **Isolation.** No test reads or writes a real ``~/.meshbook``:
   MESHBOOK_CONFIG_DIR is a fresh temp dir holding a signed-in config
   (``mb_token_test``, base ``https://mesh.test``, active mesh MESH), and the
   other MESHBOOK_* variables are cleared. A test that wants something else
   rewrites it.

2. **No network.** ``meshbook.client._urlopen`` (the SDK's transport seam) is
   a ``Router`` for every test; anything unrouted fails the test.

3. **Every request is a registered SDK endpoint.** The SDK calls
   ``_on_request(method, url)`` for each request; the hook asserts the
   (method, path) matches ``meshbook.endpoints.ENDPOINTS`` (public since SDK
   0.4.1; 0.12.0 imported the private ``_endpoints``), so a CLI verb
   that bypassed the SDK's registry (the raw ``request()`` escape hatch)
   fails here. Since 0.14.0 (critique C-09) the query parameter NAMES and
   the top-level body keys are checked against the pinned spec too
   (``tests/contract/openapi.json``, byte-identical to meshbook-sdk's), so
   a parameter the server would silently ignore fails the test that sent
   it. Every request seen is also recorded: when
   ``MESH_CONTRACT_CALLS`` names a file, the session writes the distinct
   (method, path-template) pairs there for ``scripts/contract_check.py
   --calls`` (the CI contract step).
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import meshbook.client as mc
import pytest
from meshbook.endpoints import ENDPOINTS

from tests._fake import BASE, MESH, Router, meshes_payload

_TEMPLATES = [
    (ep.method, ep.path,
     re.compile("^" + re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(ep.path)) + "$"))
    for ep in ENDPOINTS.values()
]

#: (METHOD, path template) for every request the whole suite sent.
SEEN: set[tuple[str, str]] = set()

#: The pinned server spec (the same file as meshbook-sdk's, critique C-09).
_SPEC = json.loads(
    (Path(__file__).parent / "contract" / "openapi.json").read_text(encoding="utf-8"))


def _template(method: str, url: str) -> str | None:
    path = urllib.parse.urlsplit(url).path
    for m, template, rx in _TEMPLATES:
        if m == method and rx.match(path):
            return template
    return None


def _operation(method: str, url: str) -> dict[str, Any] | None:
    template = _template(method, url)
    if template is None:
        return None
    return _SPEC["paths"].get(template, {}).get(method.lower())


def undeclared_query(method: str, url: str) -> list[str]:
    """Query parameters the route does not declare in the pinned spec.

    0.13.0's fake matched METHOD + path and ignored the query entirely, so a
    renamed filter (the 'done' vs 'Done' class one level up: a parameter the
    server does not read) passed every test (critique C-09). FastAPI drops
    unknown query parameters without a word. ``limit``/``offset`` are allowed
    on a route that declares no ``limit``: the SDK pages those itself."""
    op = _operation(method, url)
    if op is None:
        return []
    declared = {p["name"] for p in op.get("parameters", []) if p.get("in") == "query"}
    emulated = {"limit", "offset"} if "limit" not in declared else set()
    sent = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    return sorted(k for k in sent if k not in declared and k not in emulated)


def _schema(node: dict[str, Any]) -> dict[str, Any]:
    ref = node.get("$ref")
    if isinstance(ref, str):
        return _SPEC["components"]["schemas"][ref.rsplit("/", 1)[-1]]
    return node


def undeclared_body(method: str, url: str, body: Any) -> list[str]:
    """Top-level body keys the route's model does not declare (a camelCase
    key whose snake_case twin is declared counts: the server's models accept
    both). An open schema (a raw dict) cannot be checked and passes."""
    if not isinstance(body, dict):
        return []
    op = _operation(method, url)
    if op is None:
        return []
    content = ((op.get("requestBody") or {}).get("content") or {}).get("application/json")
    if not content:
        return []
    schema = _schema(content.get("schema") or {})
    keys: set[str] = set()
    for s in [_schema(x) for x in schema.get("anyOf", [])] or [schema]:
        if s.get("type") == "null":
            continue
        if "properties" not in s or s.get("additionalProperties") not in (None, False):
            return []
        keys |= set(s["properties"])

    def snake(name: str) -> str:
        return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()

    return sorted(k for k in body if k not in keys and snake(k) not in keys)


def write_config(cfg: dict[str, Any]) -> Path:
    path = Path(os.environ["MESHBOOK_CONFIG_DIR"]) / "config"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path


def read_config() -> dict[str, Any]:
    path = Path(os.environ["MESHBOOK_CONFIG_DIR"]) / "config"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


DEFAULT_CONFIG = {"token": "mb_token_test", "base": BASE, "active_mesh_id": MESH}


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path_factory, monkeypatch):
    d = tmp_path_factory.mktemp("meshbook-config")
    monkeypatch.setenv("MESHBOOK_CONFIG_DIR", str(d))
    for var in ("MESHBOOK_TOKEN", "MESHBOOK_BASE", "MESHBOOK_MESH"):
        monkeypatch.delenv(var, raising=False)
    write_config(DEFAULT_CONFIG)
    yield d


@pytest.fixture(autouse=True)
def api(monkeypatch) -> Router:
    """The fake transport. Knows one route by default: your mesh list."""
    router = Router()
    router.add("GET", "/api/meshes", meshes_payload((MESH, "Test Mesh")))
    monkeypatch.setattr(mc, "_urlopen", router)
    sleeps: list[float] = []
    monkeypatch.setattr(mc, "_sleep", sleeps.append)
    router.sleeps = sleeps  # type: ignore[attr-defined]

    def hook(method: str, url: str) -> None:
        template = _template(method, url)
        assert template is not None, (
            f"{method} {urllib.parse.urlsplit(url).path} is not a meshbook-sdk registry "
            "endpoint: every CLI request must go through an SDK namespace method"
        )
        extra = undeclared_query(method, url)
        assert not extra, (
            f"{method} {urllib.parse.urlsplit(url).path} sent query {extra} that the pinned "
            "spec does not declare: the server would silently ignore them"
        )
        SEEN.add((method, template))

    def body_hook(method: str, url: str, body: Any) -> None:
        extra = undeclared_body(method, url, body)
        assert not extra, (
            f"{method} {urllib.parse.urlsplit(url).path} sent body keys {extra} that the "
            "route's model does not declare in the pinned spec: the server would drop them"
        )

    monkeypatch.setattr(mc, "_on_request", hook)
    monkeypatch.setattr(mc, "_on_body", body_hook)
    return router


@dataclass
class Result:
    rc: int
    out: str
    err: str

    def json(self) -> Any:
        return json.loads(self.out)

    def err_json(self) -> Any:
        return json.loads(self.err.strip().splitlines()[-1])


@pytest.fixture()
def run(capsys) -> Callable[..., Result]:
    """``run("tasks", "list")`` → Result(rc, out, err), through cli.main()."""
    from mesh import cli

    def _run(*argv: str) -> Result:
        try:
            rc = cli.main(list(argv))
        except SystemExit as e:  # argparse --help / usage errors
            rc = int(e.code or 0)
        cap = capsys.readouterr()
        # 0.14.0's last-resort handler turns ANY exception into exit 70, the
        # suite's own guards (an unrouted request, a query the spec lacks)
        # included: those must fail the test loudly, never pass as "rc != 0".
        if rc == 70 and "AssertionError at tests/" in cap.err:
            pytest.fail(f"a test guard fired inside the command: {cap.err}")
        return Result(rc, cap.out, cap.err)

    return _run


def pytest_sessionfinish(session, exitstatus):
    target = os.environ.get("MESH_CONTRACT_CALLS")
    if not target:
        return
    calls = [{"method": m, "path": p} for m, p in sorted(SEEN)]
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    Path(target).write_text(json.dumps(calls, indent=2) + "\n", encoding="utf-8")
