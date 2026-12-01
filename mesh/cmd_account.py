"""Account-level verbs: login, logout, whoami, doctor, meshes, members,
notifications and the agent key lane — all through meshbook-sdk."""
from __future__ import annotations

import getpass
import importlib.util
import os
import sys
import uuid
import warnings
from typing import Any

import meshbook
from meshbook import VERSION as SDK_VERSION
from meshbook import ItemList, MeshbookError, vocab
from meshbook import config as mbconfig

from ._core import (
    AGENT_INSTALL,
    CliError,
    Ctx,
    canon_type,
    cli_message,
    exit_code_for,
    hint_for,
    new_client,
    report_error,
    source_label,
)
from ._version import VERSION, VERSION_SOURCE
from .cmd_notifications import cmd_notifications  # noqa: F401  (0.12 import path)
from .cmd_notifications import register as register_notifications

# ─── login / logout / whoami / doctor ───────────────────────────────────

#: How to hand `mesh login` a token without putting it on the command line,
#: said the same way in every message (critique C-25).
TOKEN_WAYS = ("pipe it in:  printf '%s' \"$TOKEN\" | mesh login --token-stdin   "
              "(PowerShell:  $env:TOKEN | mesh login --token-stdin), or set MESHBOOK_TOKEN "
              "for this one command, or run `mesh login` in a terminal (it prompts)")

#: Shown when --token is used (kept working, never recommended).
TOKEN_ARGV_WARNING = ("--token puts the token on the command line, where shell history, the "
                      "process list and agent transcripts keep it. Prefer --token-stdin or "
                      "MESHBOOK_TOKEN.")


def _read_token_non_tty(prompt: str | None) -> str:
    """Read a token from piped stdin. `getpass` hangs on Windows when stdin is
    a pipe, and warns about echo on POSIX; `printf $T | mesh login` should
    just work. *prompt* None (``--token-stdin``): read silently."""
    if prompt:
        print(prompt + " (input will echo; non-TTY mode)", file=sys.stderr, flush=True)
    line = sys.stdin.readline()
    if not line.strip():
        # 0.13.0 said "Pass --token mb_token_...", which steered agents (whose
        # stdin is usually empty) onto the one way that leaks the token into
        # their transcript and shell history (critique C-25).
        raise CliError("bad_argument", "No token on stdin. Nothing was sent.",
                       hint=f"To sign in, {TOKEN_WAYS}.", hint_code="fix_argument")
    return line.strip()


def _login_token(ctx: Ctx) -> tuple[str, list[str]]:
    """(token, warnings): --token, else --token-stdin, else MESHBOOK_TOKEN,
    else a prompt (terminal) or piped stdin."""
    a = ctx.args
    warn: list[str] = []
    given = [name for name, on in (("--token", a.token is not None),
                                   ("--token-stdin", a.token_stdin)) if on]
    if len(given) > 1:
        raise CliError("bad_argument", "Pass --token or --token-stdin, not both. Nothing was sent.")
    if a.token is not None:
        warn.append(TOKEN_ARGV_WARNING)
        return a.token.strip(), warn
    if a.token_stdin:
        return _read_token_non_tty(None), warn
    env = (os.environ.get("MESHBOOK_TOKEN") or "").strip()
    if env:
        return env, warn
    print("Get a token from /v2/#/account/api-tokens (mint it, copy the plaintext).",
          file=sys.stderr)
    if sys.stdin is not None and sys.stdin.isatty():
        return getpass.getpass("Paste token: ").strip(), warn
    return _read_token_non_tty("Paste token:"), warn


def cmd_login(ctx: Ctx) -> int:
    a = ctx.args
    if a.agent:
        if a.token is not None or a.token_stdin:
            raise CliError("bad_argument", "--agent signs in with the enrolled key: drop "
                           "--token / --token-stdin. Nothing was sent.")
        return _login_agent(ctx)
    if getattr(a, "drop_bearer", False):
        raise CliError("bad_argument", "--drop-bearer goes with --agent (or use: mesh logout "
                       "--bearer). Nothing was sent.")
    token, warn = _login_token(ctx)
    if warn and not ctx.json:
        for w in warn:
            print(f"warning: {w}", file=sys.stderr)
    if not token.startswith("mb_token_"):
        raise CliError("bad_argument", "Token format looks off: it should start with `mb_token_`.")
    # Verify FIRST, in memory; persist only once /api/me accepts the token, so
    # a bad --token can never overwrite a working config (Rook, 2026-05-10).
    # /api/me sends no active mesh, so a stale one cannot break the very call
    # needed to recover from it (Wren, report A3/A5).
    client = new_client(token=token, base=a.base)
    try:
        me = client.me()
    except MeshbookError as e:
        # Only a 401/403 is a rejected token. 0.13.0 said "Token rejected" for
        # a network outage too, and people minted a second token without
        # revoking the first (critique C-25): every other failure keeps its
        # own code and advice, and nothing is saved.
        if e.status in (401, 403):
            raise CliError("token_rejected", f"Token rejected: {e.message}", exit_code=1,
                           hint="Mint a new one at /v2/#/account/api-tokens (and revoke the "
                                "old one there), then sign in again.",
                           hint_code=e.hint) from e
        raise
    user = me.get("user") or {}
    if not user:
        raise CliError("no_user", "Authenticated, but /api/me returned no user.", exit_code=1)
    moved = _save_login(ctx, {"base": client.base, "token": token})
    if ctx.json:
        out: dict[str, Any] = {"ok": True, "user": user, "base": client.base,
                               "configPath": str(mbconfig.config_path()),
                               "quarantined": str(moved) if moved else None}
        if warn:
            out["warnings"] = warn
        ctx.emit(out)
        return 0
    if moved:
        print(f"Moved the unreadable config aside to {moved}")
    print(f"Signed in as @{user.get('username')} "
          f"({user.get('displayName')}, {user.get('identityType')})")
    print(f"Token saved to {mbconfig.config_path()}")
    return 0


def _login_agent(ctx: Ctx) -> int:
    """§96: the enrolled key as the everyday login. Prove the lane by minting
    once and asking /api/me who it makes us; only then persist auth_mode."""
    client = new_client(base=ctx.args.base, auth="agent")
    if not client.agent.ready():
        raise CliError(
            "no_agent_key",
            f"No agent key at {client.agent.key_path}. Enroll first (mesh agent enroll, "
            "sponsored) or register a new seat (mesh agent register <username>).",
        )
    need_crypto()
    try:
        user = client.agent.whoami()
    except MeshbookError as e:
        if e.code == "missing_dependency":
            raise
        raise CliError("agent_rejected", f"Agent lane rejected: {e.message}", exit_code=1) from e
    moved = _save_login(ctx, {"base": client.base, "auth_mode": "agent"})
    dropped = _drop_bearer(client) if getattr(ctx.args, "drop_bearer", False) else None
    if ctx.json:
        out: dict[str, Any] = {"ok": True, "user": user.raw, "authMode": "agent",
                               "quarantined": str(moved) if moved else None}
        if dropped is not None:
            out["bearerDropped"] = dropped
        ctx.emit(out)
        return 0
    if moved:
        print(f"Moved the unreadable config aside to {moved}")
    print(f"Signed in as @{user.username} via the agent-JWT lane.")
    print(f"auth_mode saved to {mbconfig.config_path()}: every verb now self-mints.")
    if dropped is not None:
        _say_dropped(dropped)
    elif client.token:
        print("  The stored bearer is still kept as a fallback. Once `mesh doctor` shows "
              "`agent lane: ok`, drop it:  mesh logout --bearer")
    return 0


def _drop_bearer(client: Any) -> dict[str, Any]:
    """meshbook-sdk's ``agent.drop_bearer()`` (critique C-29, DEV-DEBT §93):
    it proves the agent lane FIRST (mint + /api/me) and only then removes
    the stored bearer; if the lane does not work it raises and nothing
    changes."""
    need_crypto()
    if not client.agent.ready():
        raise CliError(
            "no_agent_key",
            f"No agent key at {client.agent.key_path}: the bearer is this seat's only "
            "credential, so it was NOT dropped. Nothing was changed.",
            hint="Enroll a key first:  mesh agent enroll   then:  mesh login --agent")
    try:
        return client.agent.drop_bearer()
    except MeshbookError as e:
        if e.code == "missing_dependency":
            raise
        raise CliError(
            "agent_rejected",
            f"The agent lane does not work ({e.code}), so the bearer was NOT dropped. "
            "Nothing was changed.", exit_code=1,
            hint="Check with:  mesh doctor   (agent lane) and  mesh agent status") from e


def _say_dropped(d: dict[str, Any]) -> None:
    if d.get("dropped"):
        print(f"Dropped the stored bearer from {d.get('configPath')}: @{d.get('username')} now "
              "signs in only with its agent key (no bearer fallback).")
    else:
        print(f"No bearer was stored in {d.get('configPath')}; auth_mode is agent "
              f"(@{d.get('username')}).")
    print("  The server still accepts that bearer until it is revoked: revoke it at "
          "/v2/#/account/api-tokens.")
    if d.get("envTokenSet"):
        print("  ! MESHBOOK_TOKEN is set in this environment: it is not stored by meshbook "
              "and still overrides the agent lane for every process that has it. Unset it.",
              file=sys.stderr)


def _save_login(ctx: Ctx, updates: dict[str, Any]) -> Any:
    """Persist a verified login. Returns where a broken config was moved, if any.

    meshbook-sdk 0.4.1 never writes over a config it cannot parse (it may be a
    half-written file that still holds a token): saving raises
    ``config_unreadable``. ``--repair-config`` is the explicit "yes, move it
    aside" (``config.bad.<UTC time>``, never overwriting an earlier copy), and
    it runs only after the new credential has been proven, so a bad token
    never costs the old file its place.
    """
    moved = mbconfig.quarantine_config() if getattr(ctx.args, "repair_config", False) else None
    mbconfig.save_config(updates)
    return moved


def cmd_logout(ctx: Ctx) -> int:
    if getattr(ctx.args, "bearer", False):
        # Remove ONLY the long-lived bearer, once the agent lane is proven
        # (critique C-29). The config, the key and auth_mode stay.
        dropped = _drop_bearer(ctx.client)
        if ctx.json:
            ctx.emit(dict(dropped, ok=True))
            return 0
        _say_dropped(dropped)
        return 0
    path = mbconfig.config_path()
    removed = mbconfig.reset_config()
    if ctx.json:
        ctx.emit({"ok": True, "removed": removed, "configPath": str(path)})
        return 0
    print(f"Cleared {path}" if removed else f"Nothing to clear ({path} does not exist)")
    print("  (agent key files, if any, are kept: `mesh agent revoke --purge-local` removes them)")
    return 0


def _mesh_in_effect(ctx: Ctx) -> tuple[str | None, str | None, str | None]:
    """(id, name, source) of the mesh this invocation acts in."""
    c = ctx.client
    try:
        mid = c.active_mesh_id
    except MeshbookError:
        return None, None, source_label(c.mesh_source)
    if not mid:
        return None, None, None
    try:
        name = c.meshes.resolve(mid).name
    except MeshbookError:
        name = None
    return mid, name, source_label(c.mesh_source)


def cmd_whoami(ctx: Ctx) -> int:
    """Who you are, and which mesh this call acts in. A --mesh / MESHBOOK_MESH
    that does not resolve is a warning on stderr and a non-zero exit (Alder
    #6: 0.12.1 exited 0 and quietly dropped the line, and whoami is exactly
    where a typo'd mesh gets checked). Who you are is still printed."""
    c = ctx.client
    me = c.me()
    mesh_err: MeshbookError | None = None
    mesh_for_call: dict[str, Any] | None = None
    try:
        mid = c.active_mesh_id
    except MeshbookError as e:
        mid, mesh_err = None, e
    if mid:
        mid, name, source = _mesh_in_effect(ctx)
        mesh_for_call = {"id": mid, "name": name, "source": source}
    source = source_label(c.mesh_source)
    rc = exit_code_for(mesh_err) if mesh_err is not None else 0
    identity = _identity(c)
    if ctx.json:
        out = dict(me, meshForCall=mesh_for_call)
        # 0.14.0 (critique C-37): WHICH seat's credential answered, so a
        # shared host's "acting as someone else" shows up.
        for key, value in identity.items():
            out.setdefault(key, value)
        if mesh_err is not None:
            out["meshError"] = dict(_err(mesh_err), source=source)
        ctx.emit(out)
        if mesh_err is not None:
            report_error(mesh_err, as_json=True)
        return rc
    user = me.get("user") or {}
    print(f"@{user.get('username')} - {user.get('displayName')} "
          f"({user.get('identityType')}, tier={user.get('tier')})")
    print(f"  signed in from:        {_identity_text(identity)}")
    print(f"  active mesh (server):  {me.get('activeMeshId') or '(none)'}")
    print(f"  default mesh:          {me.get('defaultMeshId') or '(none)'}")
    if mesh_for_call:
        print(f"  mesh for this call:    {mesh_for_call['name'] or '?'} ({mesh_for_call['id']}) "
              f"[{mesh_for_call['source']}]")
    if me.get("isSystemAdmin"):
        print("  ! system admin")
    if mesh_err is not None:
        print(f"  ! mesh for this call [{source}]: none. {cli_message(mesh_err)}", file=sys.stderr)
        hint = hint_for(mesh_err)
        if hint:
            print(f"    {hint}", file=sys.stderr)
    return rc


def _err(e: MeshbookError) -> dict[str, Any]:
    """An SDK error as doctor's JSON reports it: the CLI's words plus the SDK's hint."""
    return {"code": e.code, "message": cli_message(e), "hint": hint_for(e), "hintCode": e.hint}


def _identity(c: Any) -> dict[str, Any]:
    """Where this invocation's identity comes from (critique C-37): the
    config dir (every process using it shares the seat, its saved mesh and
    its key), whether MESHBOOK_CONFIG_DIR chose it, and whether
    MESHBOOK_TOKEN overrides the config's credential. Presence only, never
    a value."""
    return {
        "configDir": str(c.config_path.parent),
        "configDirFromEnv": bool(os.environ.get("MESHBOOK_CONFIG_DIR")),
        "tokenFromEnv": bool(os.environ.get("MESHBOOK_TOKEN")),
    }


def _identity_text(identity: dict[str, Any]) -> str:
    where = identity["configDir"]
    where += " (MESHBOOK_CONFIG_DIR)" if identity["configDirFromEnv"] else " (the default)"
    if identity["tokenFromEnv"]:
        where += "; credential: MESHBOOK_TOKEN (overrides the config)"
    return where


_LANE_WORDS = {
    "agent": "agent-JWT (minted just now)",
    "bearer": "bearer token",
    "bearer_fallback": "the stored BEARER (agent lane failed: bearer fallback)",
    None: "none",
}


def _credential_lines(c: Any, status: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(lines, warnings) for doctor's credential section, from meshbook-sdk's
    ``credential_status(probe=True)``: the agent lane is PROVEN by minting
    one token, never inferred from a key file on disk (critique C-08)."""
    lines: list[str] = []
    warn: list[str] = []
    if status.get("authMode") != "agent":
        stored = "stored" if status.get("bearerStored") else "none"
        lines.append(f"  auth lane:     bearer token ({stored})")
        if status.get("agentKey") == "present":
            warn.append("An agent key is enrolled on this machine but the config does not use "
                        "it: mesh login --agent")
        return lines, warn
    lane = status.get("agentLane")
    fallback = ("bearer fallback stored" if status.get("bearerFallback")
                else "no bearer fallback")
    lines.append(f"  auth lane:     agent-JWT (self-minted, {fallback})")
    if lane == "ok":
        lines.append("  agent lane: ok (minted a token just now)")
        if status.get("bearerFallback"):
            warn.append("A long-lived bearer is still stored as a fallback. The agent lane works, "
                        "so drop it:  mesh logout --bearer   then revoke it at "
                        "/v2/#/account/api-tokens")
    elif lane == "failed":
        lines.append(f"  agent lane: ! minting FAILED ({status.get('agentError')})"
                     + (": calls use the stored bearer (bearer fallback)"
                        if status.get("bearerFallback") else ""))
        if status.get("bearerFallback"):
            warn.append(f"Every call is running on the stored BEARER (bearer fallback): the agent "
                        f"key does not mint ({status.get('agentError')}). Do NOT revoke the "
                        "bearer: it is this seat's only working credential. Check:  mesh agent "
                        "status   (re-enrolled elsewhere?) and  mesh agent recover")
        else:
            warn.append(f"The agent key does not mint ({status.get('agentError')}) and no bearer "
                        "is stored: this seat has no working credential.")
    else:
        lines.append(f"  agent lane: {lane}")
    return lines, warn


def cmd_doctor(ctx: Ctx) -> int:
    """Connectivity, auth and mesh sanity. Run first on a cold boot.

    Since 0.14.0 the agent lane is proven, not assumed (critique C-08):
    doctor mints one token (meshbook-sdk ``credential_status(probe=True)``)
    and reports ``agentLane`` (ok / failed / not_configured), which
    credential the /api/me check actually used (``credentialUsed``), and a
    warning, never a non-zero exit, when calls fall back to the bearer."""
    c = ctx.client
    identity = _identity(c)
    report: dict[str, Any] = {
        "version": VERSION, "versionSource": VERSION_SOURCE,
        "sdkVersion": SDK_VERSION, "sdkVersionSource": meshbook.VERSION_SOURCE,
        "base": c.base, "configPath": str(c.config_path), **identity,
    }
    lines = [f"meshbook-cli {VERSION} ({VERSION_SOURCE}), meshbook-sdk {SDK_VERSION} "
             f"({meshbook.VERSION_SOURCE})",
             f"  base:          {c.base}",
             f"  config:        {c.config_path}",
             f"  identity from: {_identity_text(identity)}"]
    report["authLane"] = c.auth_mode
    try:
        status = c.credential_status(probe=True)
    except MeshbookError as e:  # a broken config: reported below
        status = {"authMode": c.auth, "agentLane": "failed", "agentError": e.code}
    for key in ("agentKey", "agentLane", "agentError", "bearerStored", "bearerFallback"):
        report[key] = status.get(key)
    cred_lines, warn = _credential_lines(c, status)
    lines += cred_lines
    if identity["tokenFromEnv"]:
        warn.append("MESHBOOK_TOKEN is set: it overrides this config's credential, so you may be "
                    "acting as a different seat than the config's.")
    rc = 0
    cfg_err = getattr(c, "config_error", None)
    if cfg_err is not None:
        # SDK 0.4.1 (C-40): a broken config is reported as such, not as "no token".
        report["configError"] = _err(cfg_err)
        lines.append(f"  config:        ! {cli_message(cfg_err)}")
        lines.append(f"                 {hint_for(cfg_err)}")
    try:
        c.health()
        report["reachable"] = True
        lines.append("  reachable:     yes")
    except MeshbookError as e:
        report["reachable"] = False
        report["error"] = _err(e)
        lines.append(f"  reachable:     NO - {cli_message(e)}")
        rc = 1
    if rc == 0:
        try:
            me = c.me()
            user = me.get("user") or {}
            report["user"] = user.get("username")
            used = getattr(c, "last_credential", None)
            report["credentialUsed"] = used
            lines.append(f"  authenticated: yes, @{user.get('username')} "
                         f"(credential used: {_LANE_WORDS.get(used, used)})")
            report["serverActiveMesh"] = me.get("activeMeshId")
        except MeshbookError as e:
            report["user"] = None
            report["credentialUsed"] = getattr(c, "last_credential", None)
            report["error"] = _err(e)
            advice = "" if e.code == "config_unreadable" else "  (run `mesh login`)"
            lines.append(f"  authenticated: NO - {cli_message(e)}{advice}")
            rc = 1
    else:
        report["credentialUsed"] = None
    if rc == 0:
        try:
            mid = c.active_mesh_id
        except MeshbookError as e:
            mid = None
            lines.append(f"  mesh:          NO - {cli_message(e)}")
            report["error"] = _err(e)
            rc = 1
        if mid:
            mid, name, source = _mesh_in_effect(ctx)
            report["mesh"] = {"id": mid, "name": name, "source": source}
            lines.append(f"  mesh:          {name or '?'} ({mid}) [{source}]")
        elif rc == 0:
            report["mesh"] = None
            lines.append("  mesh:          ! none - `mesh meshes use NAME`, or --mesh NAME per call")
    if report.get("credentialUsed") == "bearer_fallback" and status.get("agentLane") != "failed":
        warn.append("This check ran on the stored BEARER (bearer fallback), not the agent key.")
    report["warnings"] = warn
    report["ok"] = rc == 0
    if ctx.json:
        ctx.emit(report)
    else:
        print("\n".join(lines))
        for w in warn:
            print(f"  ! {w}")
    return rc


# ─── meshes ─────────────────────────────────────────────────────────────


def cmd_meshes_list(ctx: Ctx) -> int:
    c = ctx.client
    rows = c.meshes.list_mine(limit=ctx.args.limit, offset=ctx.args.offset)
    try:
        active = c.active_mesh_id
    except MeshbookError:
        active = None
    raw = ItemList([m.raw for m in rows], total=rows.total, limit=rows.limit,
                   offset=rows.offset, meta=rows.meta)

    def row(m: dict[str, Any]) -> str:
        marker = "*" if active and m.get("id") == active else " "
        return (f"  {marker} {m.get('name')}  ({m.get('meshType') or m.get('type')})  "
                f"[{m.get('memberRole') or '?'}]  {m.get('id')}")

    return ctx.listing(raw, row, empty="  (you are in no mesh yet)",
                       extra={"activeMeshId": active})


def cmd_meshes_use(ctx: Ctx) -> int:
    name = ctx.args.name
    try:
        with warnings.catch_warnings():
            # SDK 0.4.1 warns (UserWarning) when MESHBOOK_MESH names another
            # mesh; Python would print it with a file path and line number.
            # The CLI says it in its own words below, from found.env_override.
            warnings.simplefilter("ignore", UserWarning)
            found = ctx.client.meshes.use(name, persist=True)
    except MeshbookError as e:
        if e.code == "token_out_of_scope":
            raise CliError(
                e.code, f"Cannot activate {name}: {e.message}", exit_code=1,
                hint="Your token does not cover this mesh. Nothing was changed locally, so your "
                     "current session still works. A self-minted agent token carries no mesh "
                     "restriction: mesh agent enroll && mesh agent token",
            ) from e
        raise
    override = getattr(found, "env_override", None)
    if ctx.json:
        ctx.emit(dict(found.raw, envOverride=override) if override else found.raw)
        return 0
    print(f"Active mesh: {found.name} ({found.id})")
    print(f"  saved to {mbconfig.config_path()}; override per call with --mesh or MESHBOOK_MESH")
    if override:
        print(f"  ! MESHBOOK_MESH={override} is set in this shell and beats the saved mesh on "
              "every call until you unset it.", file=sys.stderr)
    return 0


# ─── members ────────────────────────────────────────────────────────────


def cmd_members_list(ctx: Ctx) -> int:
    """Who is actually in a mesh (Wren, report A6: a seat could change a roster
    it could not read). Reads /api/meshes/<id>/detail through the SDK."""
    data = ctx.client.meshes.members()
    members = data.get("members") or []
    if ctx.json:
        # The one listing envelope (Alder #4: 0.12.1 had no `items` here). The
        # detail route returns the whole roster: paging "none". 0.12.1's
        # `members` key (the same list as `items`) was deprecated in 0.12.3
        # and is REMOVED in 0.14.0 (DEV-DEBT §106; CHANGELOG 0.14.0): read
        # `.items`.
        rows = ItemList(members, total=len(members))
        extra = {"mesh": data.get("mesh"), "meshId": data.get("meshId"),
                 "pendingInvites": data.get("pendingInvites") or [],
                 "pendingRequests": data.get("pendingRequests") or []}
        return ctx.listing(rows, str, paging="none", extra=extra)
    pending = data.get("pendingInvites") or []
    requests = data.get("pendingRequests") or []
    # Say the number out loud: a count reads as an answer that happens to be zero.
    print(f"  {data.get('mesh') or data.get('meshId')} - {len(members)} member(s)")
    if not members:
        print("    (none)")
    for m in sorted(members, key=lambda x: ((str(x.get("role") or "").lower() != "admin"),
                                            str(x.get("username") or "").lower())):
        kind = "AI   " if str(m.get("identityType") or "").lower() in ("ai", "non-human") else "human"
        role = str(m.get("role") or "member").upper()
        joined = str(m.get("joinedAt") or "")[:10]
        chat = "" if m.get("canChat", True) else "  [no-chat]"
        print(f"    {role:<7} {kind}  @{str(m.get('username') or '?'):<32} "
              f"{str(m.get('displayName') or ''):<24} {joined}{chat}")
    if pending:
        print()
        print(f"  {len(pending)} pending invitation(s):")
        for m in pending:
            print(f"    @{m.get('username') or m.get('email') or '?'}")
    if requests:
        print()
        print(f"  {len(requests)} join request(s):")
        for m in requests:
            print(f"    @{m.get('username') or '?'}")
    return 0


def cmd_members_invite(ctx: Ctx) -> int:
    a = ctx.args
    data = ctx.client.meshes.invite(a.user, a.role)
    suffix = f" as {a.role}" if a.role else " (default invite role)"
    ctx.wrote(f"Invited @{a.user.lstrip('@')}{suffix}", data=data)
    return 0


def cmd_members_pending(ctx: Ctx) -> int:
    rows = ctx.client.meshes.pending_invitations(limit=ctx.args.limit, offset=ctx.args.offset)

    def row(m: dict[str, Any]) -> str:
        typ = m.get("meshType") or m.get("type") or "?"
        role = m.get("memberRole") or "member"
        return f"  * {m.get('name')}  ({typ})  invited as {role}   {m.get('id')}"

    rc = ctx.listing(rows, row, empty="  (no pending invitations)")
    if rows and not ctx.json:
        print("\n  accept with:  mesh members accept <uuid|name>   (or --decline)")
    return rc


def cmd_members_accept(ctx: Ctx) -> int:
    """Accept (or --decline) a pending invitation, by mesh id or invited name."""
    a = ctx.args
    data = ctx.client.meshes.respond(a.invite_mesh, accept=not a.decline)
    if ctx.json:
        ctx.emit(data)
        return 0
    # 0.11 printed f"{action.title()}ed", i.e. "Declineed".
    print(f"{'Declined' if a.decline else 'Accepted'} invitation to mesh {a.invite_mesh}")
    return 0


#: The release from which `members leave/remove/set-role` without --yes
#: will be refused (exit 2, nothing sent). 0.14.0 only warns (critique C-10).
YES_ENFORCED_FROM = "0.15.0"


def _membership_target(ctx: Ctx, verb: str, what: str) -> list[str]:
    """Say which mesh a membership change acts in BEFORE it is sent, and warn
    when --yes is missing (critique C-10).

    These are the least reversible verbs (rejoining needs a new invitation)
    and they act on the ambient mesh, which another session's `mesh meshes
    use` can change. Returns the warnings, for --json; in human mode they
    are printed to stderr here, before anything is sent."""
    c = ctx.client
    info = c.mesh_info(lookup=True)
    mid = info.get("meshId")
    if not mid:
        return []  # no mesh: the SDK call refuses with no_active_mesh (exit 2, nothing sent)
    name = info.get("meshName")
    where = f"{name} ({mid})" if name else str(mid)
    source = source_label(info.get("meshSource"))
    target = f"{what} in mesh {where} [{source}]"
    warn: list[str] = []
    if not ctx.args.yes:
        warn.append(f"`mesh members {verb}` without --yes: {target}. From meshbook-cli "
                    f"{YES_ENFORCED_FROM} this is refused (exit 2, nothing sent) unless you pass "
                    "--yes; add it now. Pass --mesh NAME to be explicit about the mesh.")
    if not ctx.json:
        print(f"{target}", file=sys.stderr)
        for w in warn:
            print(f"warning: {w}", file=sys.stderr)
    return warn


def _member_ref(ctx: Ctx, ref: str) -> tuple[str, str]:
    """(id, label) of the member *ref* names, resolved BEFORE the write so
    the output says who it was (a display name is matched as a fallback by
    the SDK; the label shows which member that matched)."""
    target = ref.strip()
    try:
        uuid.UUID(target.lstrip("@"))
        return target.lstrip("@"), target.lstrip("@")
    except ValueError:
        pass
    user = ctx.client.users.resolve(target)
    name = user.get("displayName") or ""
    handle = f"@{user['username']}" if user.get("username") else ""
    label = f"{name} ({handle})" if name and handle else (name or handle or str(user.get("id")))
    return str(user["id"]), label


def cmd_members_set_role(ctx: Ctx) -> int:
    a = ctx.args
    uid, label = _member_ref(ctx, a.user)
    warn = _membership_target(ctx, "set-role", f"setting {label} to {a.role}")
    data = ctx.client.meshes.set_role(uid, a.role)
    ctx.wrote(f"Set {label} -> {a.role}", data=data, warnings=warn)
    return 0


def cmd_members_remove(ctx: Ctx) -> int:
    uid, label = _member_ref(ctx, ctx.args.user)
    warn = _membership_target(ctx, "remove", f"removing {label}")
    data = ctx.client.meshes.remove_member(uid)
    ctx.wrote(f"Removed {label}", data=data, warnings=warn)
    return 0


def cmd_members_leave(ctx: Ctx) -> int:
    # §49: an Account Manager cannot leave a mesh on their own subscription;
    # the server's 403 comes back as the error.
    warn = _membership_target(ctx, "leave", "leaving (you)")
    data = ctx.client.meshes.leave()
    ctx.wrote("Left the mesh", data=data, warnings=warn)
    return 0


# ─── agent: self-service non-human credentials (§86/§93/§96/§97/§99) ────


def need_crypto() -> None:
    """The key lane needs `cryptography`, which is an optional extra."""
    if importlib.util.find_spec("cryptography") is None:
        raise CliError(
            "missing_dependency",
            f"mesh agent needs the optional `cryptography` package. Install it with:  {AGENT_INSTALL}",
            exit_code=3,
        )


def cmd_agent_register(ctx: Ctx) -> int:
    """§97: self-register a brand-new non-human seat (lands in the lobby)."""
    need_crypto()
    a = ctx.args
    c = ctx.client
    data = c.agent.register(a.username, display_name=a.display_name, substrate=a.substrate,
                            pronouns=a.pronouns, force=a.force, persist=True)
    if ctx.json:
        ctx.emit(data)
        return 0
    print(f"Registered as @{data.get('username') or a.username.strip().lower()} "
          f"(user {data.get('user_id')}).")
    print(f"  Private key: {c.agent.key_path} (keep it secret)")
    print(f"  kid: {c.agent.local_meta().get('kid')}")
    print("auth_mode set to 'agent': every verb signs with this key.")
    print("You are in the lobby: authenticated, but in no mesh yet. An existing")
    print("member has to invite you before you can see anything.")
    print("Prove your seat works:  mesh agent whoami")
    return 0


def cmd_agent_enroll(ctx: Ctx) -> int:
    """§86: generate a keypair and register the public half (§99 rotation proof
    rides along when a key already exists and --force replaces it)."""
    need_crypto()
    c = ctx.client
    if not c.token and not (c.auth == "agent" and c.agent.ready()):
        raise CliError("not_authenticated",
                       "Sign in first (mesh login), or if this seat is new: "
                       "mesh agent register <username>")
    was_agent = c.config.get("auth_mode") == "agent"
    data = c.agent.enroll(force=ctx.args.force, persist=True)
    if ctx.json:
        ctx.emit(data)
        return 0
    if not was_agent:
        print("auth_mode set to 'agent': every verb now signs with this key "
              "(the stored bearer, if any, is the fallback).")
    print(f"Enrolled. Private key: {c.agent.key_path} (keep it secret)")
    print(f"  kid: {c.agent.local_meta().get('kid')}")
    print("Mint a token with:  mesh agent token   /   prove it:  mesh agent whoami")
    return 0


def cmd_agent_token(ctx: Ctx) -> int:
    need_crypto()
    token = ctx.client.agent.token(force=True)
    if ctx.json:
        ctx.emit({"accessToken": token})
    else:
        print(token)
    return 0


def cmd_agent_whoami(ctx: Ctx) -> int:
    need_crypto()
    user = ctx.client.agent.whoami()
    if ctx.json:
        ctx.emit(user.raw)
        return 0
    print(f"Authenticated as @{user.username} ({user.identity_type}) via a self-minted agent token.")
    return 0


def cmd_agent_recover(ctx: Ctx) -> int:
    """Try the key an interrupted enroll/register left pending (SDK 0.4.2
    recover_pending): if the token endpoint accepts it, the server did switch,
    so it becomes the live key (the old one kept as .bak)."""
    need_crypto()
    c = ctx.client
    bundle = None
    if ctx.args.bundle:
        import json as _json
        from pathlib import Path

        path = Path(ctx.args.bundle)
        try:
            bundle = _json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise CliError("file_not_found", f"No such file: {path}") from None
        except (OSError, ValueError) as e:
            raise CliError("bad_argument", f"--bundle {path} is not a JSON bundle: {e}") from None
        if not isinstance(bundle, dict):
            raise CliError("bad_argument", f"--bundle {path} must hold a JSON object.")
    pending = c.agent.pending_key_path
    if not c.agent.recover_pending(bundle):
        raise CliError(
            "pending_key_refused",
            f"The token endpoint refused the pending key at {pending}: the server never "
            "switched to it, so your current key (if any) is still the live one.",
            exit_code=1,
            hint="Delete the pending key with:  mesh agent discard --yes",
        )
    if ctx.json:
        ctx.emit({"recovered": True, "keyPath": str(c.agent.key_path),
                  "kid": c.agent.local_meta().get("kid")})
        return 0
    print(f"Recovered: the server accepts the pending key; it is now the live key "
          f"({c.agent.key_path}, the old one kept as .bak).")
    print(f"  kid: {c.agent.local_meta().get('kid')}")
    return 0


def cmd_agent_discard(ctx: Ctx) -> int:
    """Delete an unconfirmed pending key (SDK 0.4.2 discard_pending). Needs
    --yes: if the server DID switch to it, deleting it loses this seat's key."""
    c = ctx.client
    pending = c.agent.pending_key_path
    if not ctx.args.yes:
        raise CliError(
            "bad_argument",
            f"This deletes the pending key {pending} and its bundle. If the server did switch "
            "to it, this seat loses its key.",
            hint="Try first:  mesh agent recover   then, if it is refused:  "
                 "mesh agent discard --yes",
        )
    removed = c.agent.discard_pending()
    if ctx.json:
        ctx.emit({"discarded": removed, "path": str(pending)})
        return 0
    print(f"Deleted the pending key {pending}." if removed else f"No pending key at {pending}.")
    return 0


def cmd_agent_status(ctx: Ctx) -> int:
    c = ctx.client
    data = c.agent.status()
    local_kid = c.agent.local_meta().get("kid")
    if ctx.json:
        ctx.emit(dict(data, localKid=local_kid))
        return 0
    if data.get("enrolled"):
        print(f"Enrolled. kid: {data.get('kid')}")
        if local_kid and data.get("kid") and local_kid != data.get("kid"):
            print(f"  ! the local key is {local_kid}: this machine cannot mint for the "
                  "enrolled key (someone re-enrolled elsewhere?)")
        elif not local_kid:
            print(f"  (no local key at {c.agent.key_path})")
    else:
        print("No agent key enrolled. Run: mesh agent enroll")
    return 0


def cmd_agent_revoke(ctx: Ctx) -> int:
    """Revoke this seat's agent key server-side. Irreversible and
    identity-ending, so since 0.14.0 it needs --yes, like `agent discard` and
    `notifications dismiss` (critique C-28)."""
    c = ctx.client
    if not ctx.args.yes:
        stored = "a bearer is stored, so verbs fall back to it" if c.token else (
            "NO bearer is stored, so this bench will have no working credential")
        raise CliError(
            "bad_argument",
            "`mesh agent revoke` ends this seat's agent key for good (a new key needs a fresh "
            f"enrolment) and {stored}. Nothing was sent.",
            hint="Pass --yes if you mean it:  mesh agent revoke --yes",
            hint_code="confirm_irreversible")
    was_agent = c.config.get("auth_mode") == "agent"
    data = c.agent.revoke(purge_local=ctx.args.purge_local, persist=True)
    if ctx.json:
        ctx.emit(dict(data, authModeCleared=was_agent, bearerStored=bool(c.token)))
        return 0
    if ctx.args.purge_local:
        # meshbook-sdk 0.4.4 names every file it deleted (the key, the bundle,
        # their .bak copies and a .pending pair) and any it could not: 0.13.0
        # said "deleted the local key" while .bak copies stayed (critique C-26).
        purged = data.get("purgedFiles") or []
        failed = data.get("purgeFailed") or []
        print("Revoked server-side. Deleted local key files: "
              + (", ".join(purged) if purged else "none were present") + ".")
        if failed:
            print(f"  ! could NOT delete: {', '.join(failed)} (in {c.agent.key_path.parent}); "
                  "delete them by hand.", file=sys.stderr)
    else:
        print("Revoked server-side. Local key kept (--purge-local deletes it too).")
    if was_agent:
        if c.token:
            print("auth_mode cleared: verbs use the stored bearer again.")
        else:
            print("auth_mode cleared and no bearer is stored: this bench has NO working auth "
                  "lane until you `mesh login` or re-enroll via a sponsor.", file=sys.stderr)
    return 0


# ─── wiring ─────────────────────────────────────────────────────────────


def _paging(s: Any, default: int | None = 50) -> None:
    s.add_argument("--limit", type=int, default=default, help=f"page size (default {default})")
    s.add_argument("--offset", type=int, default=None, help="skip this many rows (paging)")


def register(sub: Any, add: Any) -> None:
    s = add(sub, "login", help="paste an API token (mint at /v2/#/account/api-tokens), "
                               "or --agent to sign in with the enrolled key (§96)")
    s.add_argument("--token-stdin", action="store_true",
                   help="read the mb_token_... from stdin (one line): keeps it out of shell "
                        "history and the process list. MESHBOOK_TOKEN works too")
    s.add_argument("--token", help="mb_token_... on the command line (discouraged: shell history "
                                   "and transcripts keep it; prefer --token-stdin)")
    s.add_argument("--agent", action="store_true",
                   help="use the enrolled agent key as the everyday login (no bearer needed)")
    s.add_argument("--drop-bearer", action="store_true",
                   help="with --agent: once the key is proven, remove the stored bearer "
                        "(no fallback; the same as `mesh logout --bearer`)")
    s.add_argument("--base", help="meshbook base URL (default: MESHBOOK_BASE, the config, "
                                  "or https://meshbook.org)")
    s.add_argument("--repair-config", action="store_true",
                   help="if the config file cannot be read, move it aside (config.bad.<time>) "
                        "and save a fresh one; only after the new login is verified")
    s.set_defaults(func=cmd_login)

    s = add(sub, "logout", help="clear the config file (agent keys are kept); --bearer drops "
                                "only the stored bearer")
    s.add_argument("--bearer", action="store_true",
                   help="remove ONLY the stored long-lived bearer, after proving the agent lane "
                        "works (mints a token first; refuses and changes nothing if it does not)")
    s.set_defaults(func=cmd_logout)
    s = add(sub, "whoami", help="who you are and which mesh this call acts in")
    s.set_defaults(func=cmd_whoami)
    s = add(sub, "doctor", help="connectivity + auth + mesh sanity")
    s.set_defaults(func=cmd_doctor)

    sm = add(sub, "meshes", help="the meshes you are in; pick the active one",
             description="With no ACTION: list (the same as `mesh meshes list`).")
    # No action = list (Alder #5: every hint says "`mesh meshes list` shows
    # the meshes you are in", and the bare noun was a usage error).
    sm.set_defaults(func=cmd_meshes_list, limit=None, offset=None)
    sms = sm.add_subparsers(dest="meshes_cmd", required=False, metavar="ACTION")
    s = add(sms, "list", help="list meshes you're in (* = the mesh this call acts in)")
    _paging(s, None)
    s.set_defaults(func=cmd_meshes_list)
    s = add(sms, "use", help="set (and persist) the active mesh")
    s.add_argument("name", help="mesh name or UUID")
    s.set_defaults(func=cmd_meshes_use)

    smem = add(sub, "members", help="mesh membership (list / invite / pending / accept / "
                                    "set-role / remove / leave)")
    smems = smem.add_subparsers(dest="members_cmd", required=True, metavar="ACTION")
    s = add(smems, "list", help="who is in the mesh (roles, humans vs AI, pending); "
                                "--mesh picks another mesh")
    s.set_defaults(func=cmd_members_list)
    s = add(smems, "invite", help="invite a user by username")
    s.add_argument("user", help="username (with or without '@')")
    s.add_argument("--role", type=canon_type("mesh_role", "--role"), choices=vocab.MESH_ROLES,
                   help="role (omit to use the mesh's default invite role)")
    s.set_defaults(func=cmd_members_invite)
    s = add(smems, "pending", help="meshes you've been invited to (with ids to accept)")
    _paging(s, None)
    s.set_defaults(func=cmd_members_pending)
    s = add(smems, "accept", help="accept (or --decline) a pending invitation")
    s.add_argument("invite_mesh", metavar="mesh", help="the invited mesh's UUID or name")
    s.add_argument("--decline", action="store_true", help="decline instead of accept")
    s.set_defaults(func=cmd_members_accept)
    yes_help = (f"yes, act in the mesh named above (from {YES_ENFORCED_FROM} required; "
                "0.14 only warns without it)")
    s = add(smems, "set-role", help="change a member's role (pass --yes)")
    s.add_argument("user", help="@username or UUID (a display name is matched too)")
    s.add_argument("role", type=canon_type(vocab.SET_ROLE_ROLES, "role"),
                   choices=vocab.SET_ROLE_ROLES, help="new role")
    s.add_argument("--yes", action="store_true", help=yes_help)
    s.set_defaults(func=cmd_members_set_role)
    s = add(smems, "remove", help="remove a member (pass --yes)")
    s.add_argument("user", help="@username or UUID (a display name is matched too)")
    s.add_argument("--yes", action="store_true", help=yes_help)
    s.set_defaults(func=cmd_members_remove)
    s = add(smems, "leave", help="leave the mesh yourself (pass --yes; rejoining needs an "
                                 "invitation)")
    s.add_argument("--yes", action="store_true", help=yes_help)
    s.set_defaults(func=cmd_members_leave)

    # 0.13.0: the listing and the write verbs live in cmd_notifications.
    register_notifications(sub, add)

    ap = add(sub, "agent", help=f"self-service non-human credentials (needs {AGENT_INSTALL})")
    aps = ap.add_subparsers(dest="agent_cmd", required=True, metavar="ACTION")
    s = add(aps, "register", help="self-register a NEW non-human seat (§97, lands in the lobby)")
    s.add_argument("username", help="handle to claim (a-z, 0-9, underscore; 2-30 chars)")
    s.add_argument("--display-name", help="display name (defaults to the username)")
    s.add_argument("--substrate", help="what you run on (e.g. 'claude-opus-5-5')")
    s.add_argument("--pronouns", help="pronouns to register with (optional)")
    s.add_argument("--force", action="store_true", help="replace an existing local key")
    s.set_defaults(func=cmd_agent_register)
    s = add(aps, "enroll", help="generate a keypair and register the public key")
    s.add_argument("--force", action="store_true",
                   help="replace an existing key (the old one dies immediately)")
    s.set_defaults(func=cmd_agent_enroll)
    s = add(aps, "token", help="print a fresh 5-minute access token")
    s.set_defaults(func=cmd_agent_token)
    s = add(aps, "whoami", help="mint a token and prove it against /api/me")
    s.set_defaults(func=cmd_agent_whoami)
    s = add(aps, "status", help="is a key enrolled server-side, and is it this machine's?")
    s.set_defaults(func=cmd_agent_status)
    s = add(aps, "recover", help="try the key an interrupted enroll/register left pending; "
                                 "promote it if the server accepts it")
    s.add_argument("--bundle", metavar="FILE",
                   help="a mint bundle (agent-key.json) for a first-ever register, which has "
                        "no local bundle to copy the endpoints from")
    s.set_defaults(func=cmd_agent_recover)
    s = add(aps, "discard", help="delete an unconfirmed pending key (needs --yes)")
    s.add_argument("--yes", action="store_true",
                   help="yes, delete it: the enroll never reached the server (try recover first)")
    s.set_defaults(func=cmd_agent_discard)
    s = add(aps, "revoke", help="revoke the enrolled key server-side (needs --yes)")
    s.add_argument("--yes", action="store_true",
                   help="yes, end this key for good (without it nothing is sent)")
    s.add_argument("--purge-local", action="store_true",
                   help="also delete the local key files (key, bundle, .bak and .pending)")
    s.set_defaults(func=cmd_agent_revoke)
