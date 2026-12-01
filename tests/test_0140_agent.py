"""meshbook-cli 0.14.0, the agent-lane half of the 2026-12-01 critique tests
(C-08, C-26, C-29, C-39): they need the optional `cryptography` package,
so they live apart from tests/test_0140.py, which must run without it.
Every test here fails on 0.13.0's code (98fb152) with meshbook-sdk 0.4.4."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

pytest.importorskip("cryptography")

from tests._fake import MESH, err, ok, ok_list  # noqa: E402
from tests.conftest import read_config, write_config  # noqa: E402
from tests.test_agent_auth_mode import TOKEN_PATH, _fake_jwt  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def bench(_isolated_env):
    """An enrolled key + mint bundle in the config dir (as test_agent_auth_mode's)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    d = _isolated_env
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    (d / "agent-key.pem").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    (d / "agent-key.json").write_text(json.dumps({
        "kid": "kid-old", "tokenEndpoint": "https://auth.example" + TOKEN_PATH,
        "audience": "https://auth.example/issuer/", "clientId": "meshbook-agents",
        "username": "wanderer"}), encoding="utf-8")
    write_config({"base": "https://mesh.test", "auth_mode": "agent", "active_mesh_id": MESH})
    return {"dir": d, "key": key}


# ─── C-08 / C-29: doctor proves the agent lane ──────────────────────────

def _me(api) -> None:
    api.add("GET", "/api/me", ok({"user": {"username": "wanderer", "identityType": "AI"},
                                  "activeMeshId": MESH}))


def test_c08_doctor_reports_a_dead_key_masked_by_the_bearer(bench, api, run):
    write_config({"base": "https://mesh.test", "auth_mode": "agent",
                  "token": "mb_token_fallback", "active_mesh_id": MESH})
    api.add("POST", TOKEN_PATH, err(400, "invalid_grant", "unknown key"))
    api.add("GET", "/api/health", {"ok": True})
    _me(api)
    j = run("--json", "doctor")
    assert j.rc == 0, j.err                      # a warning, not a failed health check
    rep = j.json()
    assert rep["agentLane"] == "failed"
    assert rep["credentialUsed"] == "bearer_fallback"
    assert any("Do NOT revoke the bearer" in w for w in rep["warnings"])
    h = run("doctor")
    assert "agent lane: ! minting FAILED" in h.out and "(bearer fallback)" in h.out
    assert "credential used: the stored BEARER" in h.out
    assert "agent lane: ok" not in h.out


def test_c08_doctor_reports_a_working_lane_and_suggests_dropping_the_bearer(bench, api, run):
    write_config({"base": "https://mesh.test", "auth_mode": "agent",
                  "token": "mb_token_fallback", "active_mesh_id": MESH})
    api.add("POST", TOKEN_PATH, {"access_token": _fake_jwt(int(time.time()) + 300)})
    api.add("GET", "/api/health", {"ok": True})
    _me(api)
    rep = run("--json", "doctor").json()
    assert (rep["agentLane"], rep["credentialUsed"]) == ("ok", "agent")
    assert any("mesh logout --bearer" in w for w in rep["warnings"])
    assert len(api.calls("POST", TOKEN_PATH)) == 1   # one mint proves it and serves /api/me
    h = run("doctor")
    assert "agent lane: ok (minted a token just now)" in h.out


def test_c29_logout_bearer_drops_it_only_after_proving_the_lane(bench, api, run):
    write_config({"base": "https://mesh.test", "auth_mode": "agent",
                  "token": "mb_token_fallback", "active_mesh_id": MESH})
    api.add("POST", TOKEN_PATH, err(400, "invalid_grant", "unknown key"))
    r = run("logout", "--bearer")
    assert r.rc != 0
    assert read_config()["token"] == "mb_token_fallback"      # nothing changed
    api.add("POST", TOKEN_PATH, {"access_token": _fake_jwt(int(time.time()) + 300)})
    _me(api)
    r = run("logout", "--bearer")
    assert r.rc == 0, r.err
    cfg = read_config()
    assert "token" not in cfg and cfg["auth_mode"] == "agent"
    assert "Dropped the stored bearer" in r.out and "revoke it" in r.out
    assert "mb_token_fallback" not in r.out + r.err


def test_c29_readme_says_revoke_only_once_the_lane_minted():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "to be revoked once `mesh doctor` shows `agent-JWT`" not in text
    assert "agent lane: ok" in text or "agentLane" in text
    assert "mesh logout --bearer" in text

def test_c26_purge_names_every_file_it_deleted(bench, api, run):
    d = bench["dir"]
    (d / "agent-key.pem.bak").write_text("old", encoding="utf-8")
    write_config({"base": "https://mesh.test", "auth_mode": "agent", "token": "mb_token_x"})
    api.add("POST", TOKEN_PATH, {"access_token": _fake_jwt(int(time.time()) + 300)})
    api.add("DELETE", "/api/me/agent-credentials", ok({"revoked": True}))
    r = run("agent", "revoke", "--yes", "--purge-local")
    assert r.rc == 0, r.err
    assert "agent-key.pem.bak" in r.out
    assert not (d / "agent-key.pem.bak").exists()


def test_c39_the_bearer_fallback_warning_is_shown_and_structured(bench, api, run):
    write_config({"base": "https://mesh.test", "auth_mode": "agent",
                  "token": "mb_token_fallback", "active_mesh_id": MESH})
    api.add("POST", TOKEN_PATH, err(503, "unavailable"))
    api.add("GET", "/api/tasks", ok_list([]))
    r = run("tasks", "list")
    assert r.rc == 0
    assert "meshbook: warning: agent-token mint failed" in r.err
    j = run("--json", "tasks", "list")
    assert json.loads(j.out)["items"] == []
    logs = [json.loads(x)["log"] for x in j.err.strip().splitlines()]
    assert all(x["level"] == "warning" for x in logs)
    assert "mb_token_fallback" not in r.err + j.err
