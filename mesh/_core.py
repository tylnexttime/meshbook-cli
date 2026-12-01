"""Shared plumbing for every `mesh` verb: the per-invocation context, output,
errors and stdio.

Since 0.12.0 the CLI owns no HTTP, no config file handling, no envelope
parsing, no error mapping, no agent lane and no name resolution: all of that
is meshbook-sdk (>=0.4.4,<0.5). What is left here is what only a command-line tool
needs: turning results into lines (or JSON), turning errors into exit codes,
and making sure printing can never crash.
"""
from __future__ import annotations

import codecs
import json
import logging
import os
import sys
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from meshbook import NOTHING_SENT_CODES, Client, ItemList, MeshbookError, times

from ._version import VERSION

#: The forensic label on keys this CLI enrolls (the server never parses it).
KID_PREFIX = "mesh-agent-"

#: How to get the optional agent dependency, said the same way everywhere.
AGENT_INSTALL = 'pip install "meshbook-cli[agent]"'


# ─── stdio ──────────────────────────────────────────────────────────────


def configure_stdio() -> None:
    """Make stdout/stderr UTF-8 so printing never crashes.

    On Windows a PIPED stdout (``mesh chat list | findstr x``) is encoded with
    the ANSI code page (cp1252 on most machines), and the first emoji or
    Polish letter in a message raised UnicodeEncodeError mid-listing
    (SURVEY 2026-10-19 §4, reproduced offline). A real console is unaffected
    (Python writes it with WriteConsoleW). ``errors="replace"`` is the last
    line of defence for anything UTF-8 itself cannot carry (a lone surrogate).
    """
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            continue
        enc = getattr(stream, "encoding", None) or ""
        try:
            is_utf8 = codecs.lookup(enc).name == "utf-8"
        except LookupError:
            is_utf8 = False
        reconfigure = getattr(stream, "reconfigure", None)
        if is_utf8 or reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):  # a closed or exotic stream: leave it be
            pass


#: Characters kept although their category is Cc/Cf: newline and tab (the
#: CLI's own layout), and the zero-width (non-)joiners inside emoji and
#: Indic text, which cannot move the cursor or reorder a line.
_KEEP = frozenset("\n\t‌‍")
_UNSAFE_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})


def safe_text(text: str) -> str:
    """*text* with every terminal control character made visible (critique C-24).

    Message bodies, names and titles come from other members. Printed raw,
    an ESC sequence can move the cursor and rewrite the line above (a forged
    "[time] chris: approved"), OSC 52 can write the clipboard, a carriage
    return can overwrite a line, and a bidi override can reorder what is
    shown. Every Cc/Cf/Zl/Zp character except newline, tab and the
    zero-width joiners is replaced by its escape (``\\x1b``, ``\\u202e``),
    so it is visible and inert. Used for human output only: ``--json`` is
    raw, and ``json.dumps`` already escapes control characters.
    """
    if text.replace("\n", "").replace("\t", "").isprintable():
        return text
    out: list[str] = []
    for ch in text:
        if ch not in _KEEP and unicodedata.category(ch) in _UNSAFE_CATEGORIES:
            code = ord(ch)
            out.append(f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}")
        else:
            out.append(ch)
    return "".join(out)


class _SafeStream:
    """A text stream that passes everything through :func:`safe_text`.

    Installed over stdout and stderr for human output (``main()`` restores
    the originals), so every ``print`` of server-supplied text is covered,
    not only the listings someone remembered to wrap."""

    def __init__(self, stream: Any):
        self._stream = stream

    def write(self, text: str) -> int:
        self._stream.write(safe_text(text))
        return len(text)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


def install_safe_output() -> Callable[[], None]:
    """Wrap stdout/stderr in :class:`_SafeStream`; returns the undo."""
    saved = (sys.stdout, sys.stderr)
    if sys.stdout is not None:
        sys.stdout = _SafeStream(sys.stdout)  # type: ignore[assignment]
    if sys.stderr is not None:
        sys.stderr = _SafeStream(sys.stderr)  # type: ignore[assignment]

    def undo() -> None:
        sys.stdout, sys.stderr = saved

    return undo


# ─── diagnostics (critique C-21, C-39) ──────────────────────────────────

#: The loggers the CLI shows: meshbook-sdk's (one DEBUG line per request,
#: INFO per retry sleep, WARNING when the agent lane falls back to the
#: bearer) and the CLI's own.
LOGGERS = ("meshbook", "mesh")


class _LogFormatter(logging.Formatter):
    """``meshbook: warning: ...`` for people; one JSON object per line under
    ``--json`` (``{"log": {"level", "logger", "message"}}``), so a script
    reading stderr never meets an unstructured line. The SDK never puts a
    token, header value, query value or body in a log record."""

    def __init__(self, as_json: bool):
        super().__init__()
        self.as_json = as_json

    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        if self.as_json:
            return json.dumps({"log": {"level": record.levelname.lower(),
                                       "logger": record.name, "message": message}})
        return f"meshbook: {record.levelname.lower()}: {message}"


def _not_reported_twice(record: logging.LogRecord) -> bool:
    """Drop the SDK's "config ignored" WARNING without --verbose: every verb
    already reports an unreadable config in the CLI's own words (with the
    flag to fix it), and the SDK's line names a Python function. Matched on
    the record's format string, never on the formatted message (no SDK
    release has changed it; a stable event name would be better)."""
    return not str(record.msg).startswith("meshbook config ignored")


def verbose_requested(argv: Iterable[str]) -> bool:
    """``--verbose`` anywhere on the line, or ``MESH_DEBUG`` set to anything but 0/empty."""
    flag = os.environ.get("MESH_DEBUG", "").strip().lower()
    return "--verbose" in list(argv) or flag not in ("", "0", "false", "no")


def install_log_handler(*, as_json: bool, verbose: bool) -> Callable[[], None]:
    """Show the SDK's log lines on stderr: WARNING and up by default (the
    bearer fallback must be visible), everything with ``--verbose`` /
    ``MESH_DEBUG=1``. Returns the undo (tests call ``main()`` many times)."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(_LogFormatter(as_json))
    if not verbose:
        handler.addFilter(_not_reported_twice)
    level = logging.DEBUG if verbose else logging.WARNING
    saved: list[tuple[logging.Logger, int, bool]] = []
    for name in LOGGERS:
        logger = logging.getLogger(name)
        saved.append((logger, logger.level, logger.propagate))
        logger.addHandler(handler)
        logger.setLevel(level)
        logger.propagate = False  # never also through a root handler (doubled lines)

    def undo() -> None:
        for logger, lvl, prop in saved:
            logger.removeHandler(handler)
            logger.setLevel(lvl)
            logger.propagate = prop

    return undo


# ─── errors ─────────────────────────────────────────────────────────────


class CliError(Exception):
    """A refusal raised by the CLI itself (bad flags, missing file, …).

    Reported exactly like an SDK error: a sentence (plus hint) for people,
    ``{"ok": false, "error": {...}}`` on stderr under ``--json``.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        exit_code: int = 2,
        hint: str | None = None,
        hint_code: str | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code
        self.hint = hint
        #: The SDK-style machine hint, when the CLI refuses something the SDK
        #: would refuse the same way (``use_before_cursor`` for --offset).
        self.hint_code = hint_code
        self.status = 0


#: Exit codes (README "Exit codes"; critique 2026-12-01 C-17):
#:
#: * 0 ok;
#: * 1 the server (or the network) said no, and nothing suggests a write
#:   landed;
#: * 2 nothing was written: refused before any write reached the server
#:   (not signed in, no mesh, a bad argument, a name that does not resolve,
#:   a channel in another mesh). Every code in meshbook-sdk's
#:   NOTHING_SENT_CODES maps here; 0.13.0 sent several of them (an unknown
#:   --mesh NAME, an ambiguous member) to 1, where they read as an outage;
#: * 3 an optional dependency is not installed;
#: * 4 partly done: the server was asked, and not everything is confirmed
#:   (the notification write verbs' unconfirmed ids since 0.13.0; since
#:   0.14.0 also ``partial_write``, a create/update whose tags did not all
#:   attach: the row exists, its id is printed);
#: * 5 (0.14.0) outcome unknown: a write may have reached the server (the
#:   SDK's hint ``check_before_retry``: a timeout after sending, an answer
#:   without the written row's id). Check before running it again; a job
#:   that retries on 1 must NOT retry on 5;
#: * 70 (0.14.0) an unexpected error inside the CLI (``internal_error``; the
#:   envelope is printed, the traceback only with --verbose);
#: * 130 interrupted (Ctrl-C); 141 (0.14.0) the reader of stdout went away
#:   (``mesh chat list | head -3``): no traceback, nothing on stderr.
EXIT_NOT_ALL_CONFIRMED = 4
EXIT_PARTIAL = 4
EXIT_OUTCOME_UNKNOWN = 5
EXIT_INTERNAL = 70
EXIT_INTERRUPTED = 130
EXIT_BROKEN_PIPE = 141

EXIT_CODES = {
    "not_authenticated": 2,
    "no_active_mesh": 2,
    "bad_argument": 2,
    "bad_datetime": 2,
    "bad_date": 2,
    "naive_datetime": 2,
    "bad_username": 2,
    "bad_channel": 2,
    "file_not_found": 2,
    "empty_file": 2,
    "no_agent_key": 2,
    "key_exists": 2,
    "missing_dependency": 3,
    # SDK 0.4.2: `mesh agent recover` with no pending key (nothing sent).
    "no_pending_key": 2,
    # SDK 0.4.1: local refusals, nothing written (or, for a config, nothing sent).
    "config_unreadable": 2,
    "insecure_base": 2,
    "file_exists": 2,
    "unsafe_path": 2,
    # 0.13.0: a notification write the server answered, with at least one id
    # not confirmed (unconfirmed, maybe_applied, not_found, not_in_mesh,
    # error, not_attempted). Raised by the CLI itself, never by the SDK.
    "not_all_confirmed": EXIT_NOT_ALL_CONFIRMED,
    # 0.14.0 (SDK 0.4.4, critique C-15): the row was written, a tag was not.
    "partial_write": EXIT_PARTIAL,
    # NOT "internal_error": that is also the SERVER's code for its own 500
    # (exit 1). The CLI's last-resort CliError carries exit 70 itself.
}

HINTS = {
    "no_active_mesh": (
        "Pick one:  mesh meshes use NAME  (persists), or for this call only:  "
        "mesh --mesh NAME ...  /  MESHBOOK_MESH=NAME"
    ),
    "token_out_of_scope": (
        "Your token does not cover that mesh. Switch to one it does, or use a self-minted "
        "agent token (no mesh restriction): mesh agent enroll && mesh agent token"
    ),
    "not_member": "You are not a member of that mesh. Ask an admin for an invitation.",
    "not_a_member": (
        "You are not an accepted member of that mesh. Check --mesh / MESHBOOK_MESH / "
        "`mesh meshes list`, or ask an admin for an invitation."
    ),
    "network_error": "Could not reach the server. Check connectivity and `mesh doctor`.",
    "not_authenticated": (
        "Run: mesh login  (or, for a key-holding seat: mesh agent enroll / mesh login --agent)"
    ),
    "missing_dependency": f"The agent lane needs the optional `cryptography` package:  {AGENT_INSTALL}",
    "mesh_not_found": "`mesh meshes list` shows the meshes you are in.",
    "mesh_ambiguous": "Several meshes share that name: pass the id instead.",
    "user_ambiguous": "Several members share that name: pass @username or the id.",
    "duplicate_event": "Pass --force to create it anyway.",
    "key_exists": "Pass --force to replace it (the old key stops working immediately).",
    "config_locked": "Another meshbook process is writing the config file. Try again.",
    "reader_cannot_edit": "Your role in this mesh is read-only.",
    "user_not_found": (
        "Pass the exact display name or @username (`mesh members list` shows them), or the id."
    ),
}


def _user_label(u: Mapping[str, Any]) -> str:
    name = u.get("displayName") or u.get("display_name") or ""
    handle = f"@{u['username']}" if u.get("username") else ""
    return f"{name} ({handle})" if name and handle else (name or handle)


def close_members(target: str, users: Iterable[Mapping[str, Any]], n: int = 3) -> list[str]:
    """Members whose display name or username is close to *target*: a fuzzy
    ratio (difflib), or every word of *target* starting a word of theirs
    ("Chris Tyl" -> "Christopher Tyl")."""
    import difflib

    want = target.strip().lstrip("@").casefold()
    words = want.split()
    scored: list[tuple[float, str]] = []
    for u in users:
        label = _user_label(u)
        if not label:
            continue
        best = 0.0
        for cand in (u.get("displayName") or u.get("display_name"), u.get("username")):
            text = str(cand or "").casefold()
            if not text:
                continue
            ratio = difflib.SequenceMatcher(None, want, text).ratio()
            theirs = text.split()
            if words and len(words) <= len(theirs) and all(
                any(t.startswith(w) for t in theirs) for w in words
            ):
                ratio = max(ratio, 0.9)
            best = max(best, ratio)
        if best >= 0.6:
            scored.append((best, label))
    scored.sort(key=lambda s: -s[0])
    return [label for _, label in scored[:n]]


def with_member_suggestions(err: MeshbookError, client: Client) -> MeshbookError | CliError:
    """``user_not_found`` → the same error, plus "Did you mean ...?" from the
    mesh's members (Alder #11: "user:Chris Tyl" missed "Christopher Tyl").
    The name is read from the SDK's message, the only place it is carried;
    if that or the roster read fails, the original error stands."""
    import ast
    import re

    m = re.search(r"matching ('.*'|\".*\")\.?$", err.message or "")
    if not m:
        return err
    try:
        target = str(ast.literal_eval(m.group(1)))
        users = list(client.users.list(lite=True, limit=500))
    except (ValueError, SyntaxError, MeshbookError):
        return err
    near = close_members(target, users)
    if not near:
        return err
    out = CliError(err.code, f"{err.message} Did you mean {' or '.join(near)}?",
                   exit_code=exit_code_for(err), hint=HINTS["user_not_found"],
                   hint_code=err.hint)
    out.status = err.status
    return out

#: CLI wording for meshbook-sdk's machine hints (``MeshbookError.hint``, SDK
#: 0.4.1). The SDK's messages are written for Python callers and may name
#: arguments (``overwrite=True``, ``before=``) or functions; the hint is the
#: stable channel, so the CLI branches on it, never on message text, and says
#: the same thing in flags. A hint listed here beats the per-code text in
#: :data:`HINTS`, because a raise site sets a specific hint only when the
#: code's default advice would be wrong (a write that may have landed is a
#: ``network_error`` too, but "retry" is the wrong advice for it).
HINT_TEXT = {
    "use_before_cursor": (
        "This list pages by time, not by offset: pass --before TIME (the last page's "
        "footer prints the exact value)."
    ),
    "allow_overwrite": "Pass --overwrite to replace it, or --out to save somewhere else.",
    "choose_out_path": (
        "The server's file name was unsafe for that directory. Pass --out with a file "
        "path to choose the name yourself."
    ),
    "check_before_retry": (
        "The write may already have reached the server: check (list / show) before "
        "running it again."
    ),
    "reauthenticate": (
        "The server rejected your credential. Run: mesh login  (or, for a key-holding "
        "seat: mesh agent token)"
    ),
    "fix_config": (
        "Fix the file by hand, or move it aside and sign in again:  mesh login "
        "--repair-config  (the broken file is kept as config.bad.<time>)"
    ),
    "resolve_pending_key": (
        "Try it with:  mesh agent recover  (promotes it if the server accepts it; "
        "mesh agent token tries it too). If the enroll never reached the server:  "
        "mesh agent discard --yes"
    ),
    "fix_base_url": (
        "Check --base / MESHBOOK_BASE / the config's base: it must be https:// on the "
        "apex host (plain http only for localhost)."
    ),
    "install_agent_extra": HINTS["missing_dependency"],
    # SDK 0.4.3: dismiss() without confirm=True (nothing sent).
    "confirm_irreversible": (
        "Pass --yes to dismiss for good. To record that you handled a notification, use:  "
        "mesh notifications mark-read ID  (the web page's x button marks read; it does not "
        "dismiss)."
    ),
    # SDK 0.4.2: a registry route answered with FastAPI's own 404/405, i.e.
    # the server does not have the route yet. 0.12.1 text-matched "Not Found".
    "server_too_old": (
        f"This server does not have that route: it is older than meshbook-cli {VERSION} "
        "(event edits and project members need the 2026-10-19 server)."
    ),
    # SDK 0.4.4 (critique C-06): a 5xx on a --before page. The production
    # server of 2026-12-01 fails on every older page; its fix is a server
    # deploy, after which a bad cursor is 422 invalid_before instead.
    "before_cursor_failed": (
        "The newest page (the same command without --before) works. Older pages need a "
        "server fix that is on its way; retrying with another --before value will not help."
    ),
    # SDK 0.4.4 (critique C-15): the row exists; a follow-up step failed.
    "repair_partial_write": (
        "Do NOT run the create again (that makes a second one). Attach the missing tags to "
        "the id above:  mesh tasks update ID --tags NAME  /  mesh contacts update ID --tags NAME"
    ),
    # A server with the 2026-12-01 packet: a token scoped to other meshes.
    "choose_permitted_mesh": HINTS["token_out_of_scope"],
}

#: The --mesh words for the SDK's mesh sources (``mesh_info()``,
#: ``mesh_mismatch`` details).
_SOURCE_WORDS = {"argument": "--mesh", "call": "--mesh", "env": "MESHBOOK_MESH",
                 "config": "the saved mesh (mesh meshes use)"}


def _mismatch_message(err: MeshbookError) -> str:
    d = err.details or {}
    source = _SOURCE_WORDS.get(str(d.get("meshSource") or ""), str(d.get("meshSource") or "?"))
    return (f"Channel {d.get('channelId') or '?'} is in mesh {d.get('channelMeshId') or '?'}, "
            f"but this command acts in mesh {d.get('meshId') or '?'} (from {source}). "
            "Nothing was sent.")


def _mismatch_hint(err: MeshbookError) -> str:
    d = err.details or {}
    other = d.get("channelMeshId")
    flag = f"--mesh {other}" if other else "--mesh <the channel's mesh>"
    return (f"To act in the channel's own mesh on purpose, add  {flag}. Otherwise use a "
            "channel of this mesh, by #name (`mesh channels list` shows them).")


def cli_message(err: MeshbookError | CliError) -> str:
    """The sentence a person reads. The SDK's, except where its wording is
    Python (a function to call) and the CLI has a flag for it instead. Chosen
    by hint, never by matching the message text."""
    if isinstance(err, CliError):
        return err.message
    hint = getattr(err, "hint", None)
    if hint == "install_agent_extra" or err.code == "missing_dependency":
        # The SDK names its own extra; this tool's users install the CLI's.
        return f"mesh agent needs the optional `cryptography` package. Install it with:  {AGENT_INSTALL}"
    if hint == "fix_config":
        from meshbook import config as mbconfig

        return (f"{mbconfig.config_path()} exists but cannot be read as a meshbook config. "
                "It was left untouched (it may still hold your token).")
    if hint == "resolve_pending_key":
        return ("An earlier `mesh agent enroll` / `register` left an unconfirmed agent key "
                "(the server may already be using it).")
    if hint == "confirm_irreversible":
        return ("dismiss hides notifications from this account's inbox permanently; no "
                "command undoes it. Nothing was sent.")
    if hint == "use_before_cursor":
        return "--offset is not supported here: the server ignores it."
    if hint == "before_cursor_failed":
        return (f"The server failed (HTTP {err.status or '?'}, {err.code}) reading messages "
                "older than --before: a known server defect (meshbook critique C-06).")
    if err.code == "mesh_mismatch" and (err.details or {}).get("channelMeshId"):
        return _mismatch_message(err)
    return err.message


def hint_for(err: MeshbookError | CliError) -> str | None:
    """The CLI's advice line: the CLI's own, else by SDK hint, else by code."""
    if isinstance(err, CliError):
        return err.hint
    sdk_hint = getattr(err, "hint", None)
    if sdk_hint == "match_mesh":
        return _mismatch_hint(err)
    if sdk_hint in HINT_TEXT:
        return HINT_TEXT[sdk_hint]
    # SDK 0.4.2 gives every 401 (FastAPI's bare one included) reauthenticate,
    # and a missing route server_too_old, so 0.12.1's two fallbacks (a 401
    # check and a match on the text "Not Found") are gone.
    return HINTS.get(err.code)


def exit_code_for(err: MeshbookError | CliError) -> int:
    """The exit code for an error (see the table above :data:`EXIT_CODES`).

    Order: a write whose outcome is unknown (hint ``check_before_retry``)
    is 5 whatever its code; then the CLI's explicit table; then every
    meshbook-sdk code that is only raised before a write reached the server
    (``NOTHING_SENT_CODES``) is 2; anything else is 1."""
    if isinstance(err, CliError):
        return err.exit_code
    if getattr(err, "hint", None) == "check_before_retry":
        return EXIT_OUTCOME_UNKNOWN
    if err.code in EXIT_CODES:
        return EXIT_CODES[err.code]
    if err.code in NOTHING_SENT_CODES:
        return 2
    return 1


def report_error(err: MeshbookError | CliError, *, as_json: bool) -> int:
    """Print an error to stderr (JSON under --json) and return the exit code."""
    hint = hint_for(err)
    message = cli_message(err)
    status = getattr(err, "status", 0) or 0
    if as_json:
        payload = {
            "ok": False,
            # hintCode: the SDK's stable machine hint (snake_case; None for most of
            # the CLI's own refusals), for scripts that branch; hint is for people.
            # status: the HTTP status, or null when no HTTP answer exists (a local
            # refusal, a usage error, a network failure). 0.12.1 said 0 (Alder #5).
            "error": {"code": err.code, "message": message, "hint": hint,
                      "status": status or None,
                      "hintCode": err.hint_code if isinstance(err, CliError) else err.hint},
        }
        print(json.dumps(payload), file=sys.stderr)
    else:
        print(message, file=sys.stderr)
        if hint:
            print(f"  {hint}", file=sys.stderr)
        elif status:
            print(f"  ({err.code}, HTTP {status})", file=sys.stderr)
        else:
            print(f"  ({err.code})", file=sys.stderr)
    return exit_code_for(err)


# ─── the per-invocation context ─────────────────────────────────────────

_SOURCE_LABEL = {
    "argument": "--mesh",
    "call": "--mesh",
    "env": "MESHBOOK_MESH",
    "config": "config",
    # 0.14.0: the mesh of the item the write addressed (a channel by id with
    # no mesh in effect lands in its own mesh, critique C-01).
    "item": "the channel's own mesh",
}


def source_label(source: str | None) -> str:
    """Where the mesh came from, in the words a user typed: --mesh, MESHBOOK_MESH, config."""
    return _SOURCE_LABEL.get(source or "", source or "?")


class Ctx:
    """What a verb gets: parsed args, ``--json``, and a lazily built SDK client.

    One Client per invocation, so the agent-token cache and the mesh-name
    cache are shared by every request the verb makes.
    """

    def __init__(self, args: Any):
        self.args = args
        self.json: bool = bool(getattr(args, "json", False))
        # An empty --mesh "" is passed on, not dropped: SDK 0.4.1 refuses an
        # empty mesh (bad_argument, C-10) instead of falling through to
        # MESHBOOK_MESH or the config, which is what `or None` did in 0.12.0.
        self.mesh_ref: str | None = getattr(args, "mesh", None)
        self._client: Client | None = None

    @property
    def client(self) -> Client:
        if self._client is None:
            self._client = new_client(mesh=self.mesh_ref)
        return self._client

    # ── output ──────────────────────────────────────────────────────

    def emit(self, data: Any) -> None:
        """Machine output: JSON on stdout."""
        print(json.dumps(data, indent=2, default=_json_default))

    def say(self, *lines: str) -> None:
        for line in lines:
            print(line)

    def wrote(self, *lines: str, data: Any = None, warnings: list[str] | None = None) -> None:
        """Report a write: JSON (the server's object plus where it landed) or
        the lines plus the mesh it went to.

        Since 0.14.0 (critique C-07) a JSON object gains ``meshId``,
        ``meshName`` and ``meshSource`` (additive: a key the server's row
        already has is never replaced) and, when given, ``warnings``. A
        list result (``channels add-member``) is printed unchanged."""
        if self.json:
            out: Any = data if data is not None else {}
            if isinstance(out, Mapping):
                out = dict(out)
                for key, value in self.landed(data).items():
                    out.setdefault(key, value)
                if warnings:
                    out.setdefault("warnings", list(warnings))
            self.emit(out)
            return
        self.say(*lines)
        note = self.mesh_note(data)
        if note:
            print(note)

    def landed(self, data: Any = None) -> dict[str, Any]:
        """``{"meshId", "meshName", "meshSource"}``: the mesh a write landed in.

        The WRITTEN ROW's ``meshId`` decides when it has one (meshbook-sdk
        0.4.4 sets it on every mesh-scoped write result, critique C-01):
        a channel addressed by id writes in the channel's own mesh, which is
        not always the client's. Otherwise the mesh the call was sent in
        (``client.mesh_info()``). ``meshSource`` is the SDK's word for where
        the mesh came from (``argument`` = --mesh, ``env`` =
        MESHBOOK_MESH, ``config`` = the saved mesh), or ``item`` when the
        row's own mesh is not the one in effect."""
        c = self.client
        empty: dict[str, Any] = {"meshId": None, "meshName": None, "meshSource": None}
        try:
            info: dict[str, Any] = dict(c.mesh_info(lookup=True))
        except MeshbookError:
            info = dict(empty)
        row_mesh = data.get("meshId") if isinstance(data, Mapping) else None
        if row_mesh and str(row_mesh).lower() != str(info.get("meshId") or "").lower():
            name = None
            try:
                name = c.meshes.resolve(str(row_mesh)).name or None
            except MeshbookError:
                name = None
            return {"meshId": str(row_mesh), "meshName": name, "meshSource": "item"}
        return info if info.get("meshId") else empty

    def mesh_note(self, data: Any = None) -> str | None:
        """``  mesh: The Tyl Mesh (uuid) [--mesh]`` — which mesh a write went to.

        DEV-DEBT §102.1: a script that writes and forgets which mesh is active
        posts into the wrong room. Saying it on every write makes the mistake
        visible the first time, not the tenth. Since 0.14.0 it is built from
        the written row's own mesh (critique C-01: a channel addressed by id
        lands in ITS mesh, and the note used to name the client's).
        """
        info = self.landed(data)
        mid = info.get("meshId")
        if not mid:
            return None
        source = source_label(info.get("meshSource"))
        name = info.get("meshName")
        return f"  mesh: {name} ({mid}) [{source}]" if name else f"  mesh: {mid} [{source}]"

    def listing(
        self,
        rows: ItemList[Any] | list[Any],
        render: Callable[[Any], str | Iterable[str]],
        *,
        empty: str = "  (none)",
        header: str | None = None,
        extra: Mapping[str, Any] | None = None,
        paging: str = "offset",
        cursor: str | None = None,
        limit: int | None = None,
        utc_note: bool = False,
    ) -> int:
        """Print a list result: one JSON envelope, or rows plus "N of TOTAL".

        JSON shape (every listing, §102.8 "one envelope"; 0.12.2 made it hold
        for members list too, Alder #4):
        ``{"items", "count", "total", "limit", "offset", "hasMore", "paging",
        ...extra}``, plus ``nextBefore`` when ``paging`` is ``"before"``.
        ``offset`` is null unless ``paging`` is ``"offset"`` (the other routes
        have no offset); ``limit`` is the page size asked for (*limit* fills
        it when the SDK result carries none), null when none was; ``total``
        is null when the server reports none.

        *paging* says how the next page is reached, so the footer never offers
        a flag the verb does not have: ``"offset"`` (``--offset N``),
        ``"before"`` (``--before CURSOR``, the oldest row's time; JSON adds
        ``nextBefore``) or ``"limit"`` (no next page: only a larger
        ``--limit``). The chat routes ignore offset (SDK 0.4.1 refuses it), so
        0.12.0's "more: --offset 20" footer on them pointed at the first page.

        *utc_note* (0.14.0, critique C-13): the rows carry a ``[YYYY-MM-DD
        HH:MM:SS]`` time column in UTC; a last line says so (human output
        only; the column itself is unchanged for parsers).
        """
        items = list(rows)
        total = getattr(rows, "total", None)
        rows_limit = getattr(rows, "limit", None)
        limit = rows_limit if rows_limit is not None else limit
        offset = getattr(rows, "offset", None) if paging == "offset" else None
        shown_total, more = _paging(rows, len(items), total, limit, offset)
        if paging == "before" and not cursor:
            more = False          # no time to page from: nothing to offer
        if paging == "none":
            more = False          # the whole set, in one answer
        if self.json:
            out: dict[str, Any] = {
                "items": items,
                "count": len(items),
                "total": total,
                "limit": limit,
                "offset": offset,
                "hasMore": more,
                "paging": paging,
            }
            if paging == "before":
                out["nextBefore"] = cursor if more else None
                # 0.14.1: the order is SAID, not left to position (Rook,
                # 01/12/2026: a reader who takes items[0] as current after
                # the 0.14.0 reorder fails silently). The newest row is found
                # by its createdAt, so these two stay right whatever order a
                # future SDK hands the page over in.
                out["order"] = "oldest_first"
                newest = _newest(items)
                out["newestId"] = newest.get("id") if newest else None
                out["newestAt"] = newest.get("createdAt") if newest else None
            out.update(extra or {})
            self.emit(out)
            return 0
        if header:
            print(header)
        if not items:
            print(empty)
        for item in items:
            line = render(item)
            if isinstance(line, str):
                print(line)
            else:
                for one in line:
                    print(one)
        footer = count_line(len(items), shown_total, offset, more, paging=paging, cursor=cursor)
        if footer and (items or (shown_total or 0) > 0):
            print(footer)
        if utc_note and items:
            print(UTC_NOTE)
        return 0


#: The line under every listing whose time column is UTC (critique C-13).
UTC_NOTE = "  (times are UTC)"


def count_line(
    n: int,
    total: int | None,
    offset: int | None,
    more: bool,
    *,
    paging: str = "offset",
    cursor: str | None = None,
) -> str:
    """``  20 of 134 (from offset 40) - more: --offset 60``, or for a cursor
    route ``  20 shown - more: --before 2026-10-19T07:00:00+00:00``."""
    start = (offset or 0) if paging == "offset" else 0
    if total is not None:
        text = f"  {n} of {total}"
    else:
        text = f"  {n} shown"
    if start:
        text += f" (from offset {start})"
    if more:
        if paging == "before" and cursor:
            text += f" - more: --before {cursor}"
        elif paging == "limit":
            text += " - more: raise --limit"
        elif paging == "offset":
            text += f" - more: --offset {start + n}"
    return text


def oldest_time(rows: Iterable[Mapping[str, Any]], key: str = "createdAt") -> str | None:
    """The oldest row's *key* as an aware ISO string: the ``--before`` cursor
    for the next (older) page. Server times are UTC; one sent without an
    offset is read as UTC, so the printed cursor never changes meaning when a
    user pastes it back on a machine in another zone."""
    import datetime as _dt

    best: _dt.datetime | None = None
    for row in rows:
        raw = str((row or {}).get(key) or "").strip()
        if not raw:
            continue
        if raw.endswith(("Z", "z")):
            raw = raw[:-1] + "+00:00"
        try:
            when = _dt.datetime.fromisoformat(raw)
        except ValueError:
            continue
        if when.tzinfo is None or when.tzinfo.utcoffset(when) is None:
            when = when.replace(tzinfo=_dt.timezone.utc)
        if best is None or when < best:
            best = when
    return best.isoformat() if best is not None else None


def _newest(rows: Iterable[Any], key: str = "createdAt") -> Mapping[str, Any] | None:
    """The row with the latest *key* (0.14.1): read from the times, never from
    position. Among equal times the later row wins, which matches the server's
    order. None when no row carries a readable time."""
    import datetime as _dt

    best: _dt.datetime | None = None
    found: Mapping[str, Any] | None = None
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        raw = str(row.get(key) or "").strip()
        if raw.endswith(("Z", "z")):
            raw = raw[:-1] + "+00:00"
        try:
            when = _dt.datetime.fromisoformat(raw)
        except ValueError:
            continue
        if when.tzinfo is None or when.tzinfo.utcoffset(when) is None:
            when = when.replace(tzinfo=_dt.timezone.utc)
        if best is None or when >= best:
            best, found = when, row
    return found


def _paging(
    rows: Any, n: int, total: int | None, limit: int | None, offset: int | None
) -> tuple[int | None, bool]:
    """(total worth showing, is there more?).

    The 2026-10-19 server reports TRUE totals, so a known total decides. But a
    server from before it reported the PAGE length as ``total``: a full page
    whose total equals its own length is that ambiguity, so the total is not
    shown as a fact and "more" is assumed (an empty next page is the cost). The
    SDK's ``ItemList.has_more`` says True on every full page, even when a true
    total proves it is the last one.
    """
    truncated = bool(getattr(rows, "truncated", False))
    if total is None:
        return None, bool(getattr(rows, "has_more", False))
    # SDK 0.4.2: total_exact says the server sent its paging beside a TRUE
    # total, so a full last page is the last page; only an inexact total
    # keeps the old page-length ambiguity.
    exact = bool(getattr(rows, "total_exact", False))
    if not exact and limit is not None and n >= limit and total == n:
        return None, True
    return total, total > (offset or 0) + n or truncated


def _json_default(obj: Any) -> Any:
    raw = getattr(obj, "raw", None)
    if isinstance(raw, dict):
        return raw
    return str(obj)


def new_client(*, mesh: str | None = None, **kw: Any) -> Client:
    """The one place the CLI builds an SDK client."""
    client = Client(mesh=mesh, user_agent=f"meshbook-cli/{VERSION}", **kw)
    client.agent.kid_prefix = KID_PREFIX
    return client


# ─── small formatting helpers ───────────────────────────────────────────


def ts(value: Any) -> str:
    """A server time → ``YYYY-MM-DD HH:MM:SS`` in UTC (19 characters).

    0.13.0 cut the first 19 characters of the ISO string, which was UTC only
    because the server happens to send ``+00:00``. meshbook-sdk's
    ``times.utc_label`` converts first (critique C-13); the column keeps its
    width, and every listing that shows it says "times are UTC"."""
    return times.utc_label(value)


def first_line(text: Any, width: int = 200) -> str:
    """The first line of a message body, never raising on an empty body.

    0.11 did ``body.strip().splitlines()[0]``, which raised IndexError on an
    attachment-only message (empty body) and killed the whole listing.
    """
    lines = str(text or "").strip().splitlines()
    return lines[0][:width] if lines else ""


def clip(text: Any, width: int) -> str:
    """``text[:width]`` that tolerates None (0.11 crashed on a null body/summary)."""
    return str(text or "").replace("\n", " ")[:width]


def split_tags(values: Iterable[str] | None) -> list[str] | None:
    """``--tags a,b --tags c`` → ``["a", "b", "c"]`` (None when not given)."""
    if values is None:
        return None
    out: list[str] = []
    for v in values:
        out.extend(t.strip() for t in str(v).split(",") if t.strip())
    return out


def canon_type(choices: Any, flag: str) -> Callable[[str], Any]:
    """An argparse ``type=`` that matches a value to a server vocabulary the
    way meshbook-sdk does (``meshbook.vocab.canon``: case, spaces, ``_`` and
    ``-`` ignored; plural entity names accepted), so ``--status done``
    means ``Done`` in the CLI exactly as in the SDK and the MCP (critique
    C-05). An unknown value is argparse's usage error (exit 2, nothing sent)
    listing the allowed values. *choices*: a vocabulary NAME or a tuple."""
    import argparse

    from meshbook import vocab

    def convert(value: str) -> Any:
        try:
            return vocab.canon(value, choices, flag)
        except MeshbookError as e:
            allowed = (e.details or {}).get("allowed") or []
            raise argparse.ArgumentTypeError(
                f"{value!r} is not one of {', '.join(map(str, allowed))} (any case)") from None

    convert.__name__ = flag.lstrip("-").replace("-", "_")
    return convert


def need_uuid(value: str, what: str) -> str:
    """Destructive verbs take ids, never names: a fuzzy match must not delete."""
    import uuid

    try:
        uuid.UUID(str(value).strip())
    except ValueError:
        raise CliError(
            "bad_argument",
            f"{what} must be an id (UUID), got {value!r}. Deletes never resolve names.",
        ) from None
    return str(value).strip()


__all__ = [
    "AGENT_INSTALL",
    "KID_PREFIX",
    "EXIT_BROKEN_PIPE",
    "EXIT_CODES",
    "EXIT_INTERNAL",
    "EXIT_INTERRUPTED",
    "EXIT_NOT_ALL_CONFIRMED",
    "EXIT_OUTCOME_UNKNOWN",
    "EXIT_PARTIAL",
    "UTC_NOTE",
    "install_log_handler",
    "install_safe_output",
    "safe_text",
    "verbose_requested",
    "HINT_TEXT",
    "CliError",
    "Ctx",
    "clip",
    "configure_stdio",
    "count_line",
    "cli_message",
    "exit_code_for",
    "first_line",
    "hint_for",
    "need_uuid",
    "new_client",
    "oldest_time",
    "report_error",
    "source_label",
    "split_tags",
    "ts",
]
