"""meshbook-cli 0.14.0: the CLI half of the client critique of 2026-12-01.

One block per critique item (C-xx in E:/dev/meshbook-clients-review-2026-12-01/
ITEMS.md). Every test here fails on 0.13.0's code (98fb152) run against
meshbook-sdk 0.4.4, unless its docstring says it is a guard for a case that
0.13.0 happened to get right on this Python (C-34 on 3.11+).
"""
from __future__ import annotations

import io
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from mesh import cli
from tests._fake import CH1, MESH, MESH2, T1, U1, U2, err, meshes_payload, ok, ok_list
from tests.conftest import read_config, undeclared_query, write_config

ROOT = Path(__file__).resolve().parent.parent
FEED = f"/api/entities/mesh/{MESH}/chat"
CHAN = f"/api/channels/{CH1}/messages"


def _msgs(*stamps: str) -> list[dict]:
    return [{"id": f"m{i}", "createdAt": t, "bodyMd": f"msg {i}", "authorName": "a"}
            for i, t in enumerate(stamps)]


def _two_meshes(api) -> None:
    api.add("GET", "/api/meshes", meshes_payload((MESH, "Test Mesh"), (MESH2, "Work")))


def _channel_in(api, mesh: str) -> None:
    api.add("GET", f"/api/channels/{CH1}", ok({"id": CH1, "name": "general", "meshId": mesh}))


# ─── C-02: chat reads are oldest first, as the server sends them ────────

#: What the server answers: the newest page, OLDEST FIRST (chat.py re-sorts
#: ascending). 0.13.0's fake answered newest first, which is why its
#: reversal looked right in tests.
ASC = _msgs("2026-10-19T07:00:00+00:00", "2026-10-19T08:00:00+00:00",
            "2026-10-19T09:00:00+00:00")


def _message_lines(out: str) -> list[str]:
    return [x for x in out.splitlines() if x.strip().startswith("[")]


def test_c02_channels_read_last_line_is_the_newest(api, run):
    _channel_in(api, MESH)
    api.add("GET", CHAN, ok_list(ASC, total=3))
    r = run("channels", "read", CH1)
    assert r.rc == 0, r.err
    lines = _message_lines(r.out)
    assert "msg 2" in lines[-1] and "msg 0" in lines[0]
    assert "oldest first" in r.out
    j = run("--json", "channels", "read", CH1).json()
    assert [m["id"] for m in j["items"]] == ["m0", "m1", "m2"]   # items[-1] is the latest
    assert j["meshId"] == MESH and j["channelId"] == CH1           # where it was read (C-07)


def test_c02_dm_read_last_line_is_the_newest(api, run):
    api.add("GET", "/api/users", ok_list([{"id": U1, "username": "sam", "displayName": "Sam"}]))
    api.add("POST", f"/api/meshes/{MESH}/dms/with/{U1}", ok({"id": CH1, "meshId": MESH}))
    api.add("GET", CHAN, ok_list(ASC, total=3))
    r = run("dm", "read", "sam")
    assert r.rc == 0, r.err
    assert "msg 2" in _message_lines(r.out)[-1]
    j = run("--json", "dm", "read", "sam").json()
    assert j["items"][-1]["id"] == "m2"


def test_c02_chat_list_last_line_is_the_newest_and_help_says_so(api, run, capsys):
    api.add("GET", FEED, ok_list(ASC, total=3))
    r = run("chat", "list")
    assert "msg 2" in _message_lines(r.out)[-1]
    assert run("--json", "chat", "list").json()["items"][-1]["id"] == "m2"
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["chat", "--help"])
    help_text = capsys.readouterr().out
    assert "oldest first" in help_text
    assert "(newest first)" not in help_text


# ─── C-01 / C-07: which mesh a write landed in ──────────────────────────

def test_c01_channel_uuid_from_another_mesh_is_refused_before_sending(api, run):
    _two_meshes(api)
    _channel_in(api, MESH)                       # #general lives in Test Mesh
    api.add("POST", CHAN, ok({"id": "m9"}))
    r = run("--mesh", "Work", "channels", "post", CH1, "hello")
    assert r.rc == 2, r.err                      # nothing written: exit 2
    assert not api.calls("POST", CHAN)
    assert MESH in r.err and MESH2 in r.err      # names both meshes
    assert f"--mesh {MESH}" in r.err             # and the flag to act there on purpose
    j = run("--json", "--mesh", "Work", "channels", "post", CH1, "hello")
    e = j.err_json()["error"]
    assert (e["code"], e["hintCode"]) == ("mesh_mismatch", "match_mesh")


def test_c01_the_mesh_note_names_the_channels_own_mesh(api, run):
    """No mesh in effect: a post by channel id lands in the CHANNEL's mesh,
    and the note says so (0.13.0 printed no note, or the client's mesh)."""
    write_config({"token": "mb_token_test", "base": "https://mesh.test"})   # no saved mesh
    _two_meshes(api)
    _channel_in(api, MESH2)
    api.add("POST", CHAN, ok({"id": "m9", "bodyMd": "hello"}))
    r = run("channels", "post", CH1, "hello")
    assert r.rc == 0, r.err
    assert f"mesh: Work ({MESH2}) [the channel's own mesh]" in r.out
    j = run("--json", "channels", "post", CH1, "hello").json()
    assert (j["meshId"], j["meshName"], j["meshSource"]) == (MESH2, "Work", "item")


def test_c07_every_json_write_says_where_it_landed(api, run):
    api.add("POST", "/api/companies", ok({"id": "c0ffee00-0000-0000-0000-000000000001",
                                          "name": "Acme"}))
    j = run("--json", "companies", "create", "--name", "Acme").json()
    assert (j["meshId"], j["meshName"], j["meshSource"]) == (MESH, "Test Mesh", "config")
    assert j["name"] == "Acme" and j["id"]       # the server's object is still all there
    _two_meshes(api)
    j = run("--json", "--mesh", "Work", "companies", "create", "--name", "Acme").json()
    assert (j["meshId"], j["meshSource"]) == (MESH2, "argument")


# ─── C-06: the before= 500 says what it is ──────────────────────────────

def test_c06_a_failing_before_page_says_why(api, run):
    api.add("GET", FEED, err(500, "internal_error", "Internal Server Error"))
    r = run("chat", "list", "--before", "2026-11-01T00:00:00Z")
    assert r.rc == 1
    assert "--before" in r.err and "newest page" in r.err
    assert "before=" not in r.err                # the SDK's Python wording stays out
    e = run("--json", "chat", "list", "--before", "2026-11-01T00:00:00Z").err_json()["error"]
    assert e["hintCode"] == "before_cursor_failed" and e["status"] == 500


# ─── C-28 / C-26: revoke needs --yes and names what it deleted ──────────

def test_c28_revoke_without_yes_sends_nothing(api, run):
    api.add("DELETE", "/api/me/agent-credentials", ok({"revoked": True}))
    r = run("--json", "agent", "revoke")
    assert r.rc == 2
    assert not api.calls("DELETE", "/api/me/agent-credentials")
    assert r.err_json()["error"]["hintCode"] == "confirm_irreversible"



# ─── C-10: membership verbs name the mesh and ask for --yes ─────────────

def test_c10_leave_without_yes_warns_naming_the_mesh(api, run):
    api.add("GET", "/api/me", ok({"user": {"id": U1, "username": "me"}}))
    api.add("POST", f"/api/meshes/{MESH}/remove", ok({"removed": True}))
    r = run("members", "leave")
    assert r.rc == 0, r.err                      # 0.14 warns; 0.15 will refuse
    assert f"Test Mesh ({MESH})" in r.err and "--yes" in r.err and "0.15.0" in r.err
    j = run("--json", "members", "leave")
    assert any("--yes" in w for w in j.json()["warnings"])
    r = run("members", "leave", "--yes")
    assert "warning" not in r.err and f"Test Mesh ({MESH})" in r.err


def test_c10_remove_says_which_member_a_display_name_matched(api, run):
    api.add("GET", "/api/users", ok_list([{"id": U2, "username": "sam_b", "displayName": "Sam B"}]))
    api.add("POST", f"/api/meshes/{MESH}/remove", ok({"removed": True}))
    r = run("members", "remove", "Sam B", "--yes")
    assert r.rc == 0, r.err
    assert "Sam B (@sam_b)" in r.out + r.err
    assert api.body(api.one("POST", f"/api/meshes/{MESH}/remove")) == {"userId": U2}


# ─── C-13: chat and notification times are UTC, and say so ─────────────

def test_c13_times_are_converted_to_utc_and_labelled(api, run):
    rows = [{"id": "m1", "createdAt": "2026-12-02T10:04:11+11:00", "bodyMd": "hi",
             "authorName": "a"}]
    api.add("GET", FEED, ok_list(rows))
    r = run("chat", "list")
    assert "[2026-12-01 23:04:11]" in r.out      # converted, not cut
    assert "(times are UTC)" in r.out
    api.add("GET", "/api/notifications", ok_list([
        {"id": "n1", "kind": "Mention", "createdAt": "2026-12-02T10:04:11+11:00"}]))
    r = run("notifications")
    assert "[2026-12-01 23:04:11]" in r.out and "(times are UTC)" in r.out
    j = run("--json", "chat", "list").json()
    assert j["items"][0]["createdAt"] == "2026-12-02T10:04:11+11:00"   # JSON untouched


# ─── C-14: event arithmetic is meshbook-sdk's ───────────────────────────

def test_c14_all_day_default_end_is_the_next_calendar_midnight(api, run, monkeypatch):
    """A Sydney machine (zone mapped to Australia/Sydney), no --tz: an all-day
    event on 4 Oct 2026 (DST starts at 02:00) ends at midnight starting the
    5th, +11:00. 0.13.0 added 24 hours to +10:00: 01:00 on the 5th."""
    pytest.importorskip("zoneinfo").ZoneInfo("Australia/Sydney")
    monkeypatch.setattr("mesh._when.iana_name", lambda tz=None: tz or "Australia/Sydney")
    api.add("GET", "/api/calendar-events", ok_list([]))
    api.add("POST", "/api/calendar-events", ok({"id": "e1", "title": "Away"}))
    r = run("events", "create", "--title", "Away", "--all-day",
            "--start", "2026-10-04T00:00:00+10:00")
    assert r.rc == 0, r.err
    body = api.body(api.one("POST", "/api/calendar-events"))
    from meshbook.times import parse_datetime

    assert parse_datetime(body["endAt"]) == parse_datetime("2026-10-05T00:00:00+11:00")


def test_c14_update_start_keeps_the_elapsed_duration_across_dst(api, run):
    """A 90-minute meeting moved to 01:30 on 4 Oct 2026 in Sydney ends 90
    minutes LATER in elapsed time (04:00 +11:00). 0.13.0 added 1:30 on the
    wall clock: 03:00 +11:00, an hour short."""
    pytest.importorskip("zoneinfo").ZoneInfo("Australia/Sydney")
    ev = {"id": "e1", "title": "1:1", "startAt": "2026-10-03T09:00:00+10:00",
          "endAt": "2026-10-03T10:30:00+10:00", "isAllDay": False, "eventType": "Meeting"}
    api.add("GET", "/api/calendar-events/e1", ok(ev))
    api.add("PATCH", "/api/calendar-events/e1", ok(dict(ev, startAt="2026-10-04T01:30:00+10:00",
                                                        endAt="2026-10-04T04:00:00+11:00")))
    r = run("events", "update", "e1", "--start", "2026-10-04 01:30", "--tz", "Australia/Sydney")
    assert r.rc == 0, r.err
    body = api.body(api.one("PATCH", "/api/calendar-events/e1"))
    from meshbook.times import parse_datetime

    assert parse_datetime(body["endAt"]) == parse_datetime("2026-10-04T04:00:00+11:00")
    assert "duration kept: 1:30" in r.out


# ─── C-15: a tag failure keeps the created id ───────────────────────────

def test_c15_partial_write_prints_the_id_and_exits_4(api, run):
    tag_route = f"/api/entities/task/{T1}/tags"
    api.add("POST", "/api/tasks", ok({"id": T1, "title": "Ship"}))
    api.add("POST", tag_route, ok({}), err(422, "validation_error", "bad tag"))
    api.add("GET", tag_route, ok_list([{"name": "a"}]))
    r = run("--json", "tasks", "create", "--project", "cccccccc-0000-0000-0000-000000000001",
            "--title", "Ship", "--tags", "a,b")
    assert r.rc == 4, r.err
    row = r.json()
    assert row["id"] == T1 and row["tagErrors"][0]["tag"] == "b"
    assert r.err_json()["error"]["code"] == "partial_write"
    h = run("tasks", "create", "--project", "cccccccc-0000-0000-0000-000000000001",
            "--title", "Ship", "--tags", "a,b")
    assert h.rc == 4 and T1 in h.out and "tags not all attached" in h.out


# ─── C-16: contacts by company ──────────────────────────────────────────

def test_c16_contacts_filter_by_company(api, run):
    co = "c0ffee00-0000-0000-0000-000000000001"
    api.add("GET", "/api/contacts", ok_list([]))
    assert run("contacts", "list", "--company-id", co).rc == 0
    assert api.query(api.calls("GET", "/api/contacts")[-1])["companyId"] == co
    api.add("GET", "/api/companies", ok_list([{"id": co, "name": "Acme"}]))
    assert run("contacts", "list", "--company", "Acme").rc == 0
    assert api.query(api.calls("GET", "/api/contacts")[-1])["companyId"] == co


# ─── C-05: vocabularies matched the SDK's way ───────────────────────────

def test_c05_vocabulary_values_in_any_case(api, run):
    api.add("GET", "/api/tasks", ok_list([]))
    assert run("tasks", "list", "--status", "done").rc == 0
    assert api.query(api.calls("GET", "/api/tasks")[-1])["status"] == "Done"
    api.add("GET", "/api/custom-fields", ok_list([]))
    assert run("custom-fields", "list", "--entity", "contacts").rc == 0
    assert api.query(api.one("GET", "/api/custom-fields"))["entityType"] == "contact"
    r = run("tasks", "list", "--status", "finished")
    assert r.rc == 2 and "Done" in r.err         # names the allowed values


# ─── C-17: exit codes, BrokenPipe, last resort ──────────────────────────

class _ClosedPipe(io.StringIO):
    def write(self, s: str) -> int:
        raise BrokenPipeError(32, "Broken pipe")


def test_c17_a_closed_stdout_ends_quietly(api, monkeypatch):
    api.add("GET", FEED, ok_list(ASC, total=3))
    errs = io.StringIO()
    monkeypatch.setattr(sys, "stdout", _ClosedPipe())
    monkeypatch.setattr(sys, "stderr", errs)
    rc = cli.main(["chat", "list"])
    assert rc == 141
    assert errs.getvalue() == ""                 # no traceback, nothing at all


def test_c17_an_unexpected_exception_is_an_envelope_not_a_traceback(api, run, monkeypatch):
    from mesh import cmd_work

    def boom(ctx):
        raise KeyError("secret-looking-text")

    monkeypatch.setattr(cmd_work, "cmd_tasks_list", boom)
    r = run("--json", "tasks", "list")
    assert r.rc == 70
    e = r.err_json()["error"]
    assert e["code"] == "internal_error" and "KeyError" in e["message"]
    assert "secret-looking-text" not in r.err     # the exception's text is not echoed
    assert "Traceback" not in r.err


@pytest.mark.parametrize("code, rc", [
    ("mesh_not_found", 2), ("mesh_ambiguous", 2), ("user_ambiguous", 2), ("mesh_mismatch", 2),
    ("duplicate_event", 2), ("project_not_found", 2), ("network_error", 1),
    ("forbidden", 1), ("partial_write", 4),
])
def test_c17_nothing_sent_codes_exit_2(code, rc):
    from meshbook import MeshbookError

    from mesh._core import exit_code_for

    assert exit_code_for(MeshbookError(code, "x", hint="retry_later")) == rc


def test_c17_outcome_unknown_is_exit_5():
    from meshbook import MeshbookError

    from mesh._core import exit_code_for

    assert exit_code_for(MeshbookError("network_error", "x", hint="check_before_retry")) == 5
    assert exit_code_for(MeshbookError("bad_response", "x", hint="check_before_retry")) == 5


def test_c17_readme_documents_every_exit_code():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    for code in ("`0`", "`1`", "`2`", "`3`", "`4`", "`5`", "`70`", "`141`"):
        assert f"| {code} |" in text, code


# ─── C-12: no outcome invented from an empty answer ─────────────────────

def test_c12_unreact_with_an_empty_answer_is_not_a_success(api, run):
    msg = "12121212-0000-0000-0000-000000000001"
    api.add("DELETE", f"/api/chat-messages/{msg}/reactions/%E2%9C%85", ok({}))
    r = run("--json", "chat", "unreact", msg, "\u2705")
    assert r.rc == 5, r.out                      # outcome unknown: check before retrying
    assert r.out == ""                           # 0.13.0 printed {"ok": true}


# ─── C-18: the preflight trusts what the SDK can do ─────────────────────

def _preflight(setup: str, *argv: str) -> subprocess.CompletedProcess:
    code = f"import sys; {setup}; sys.argv = ['mesh', *{list(argv)!r}]; import mesh"
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                          text=True, timeout=60)


def test_c18_stale_metadata_with_every_feature_passes():
    r = _preflight("import meshbook; meshbook.VERSION = '0.4.2'")
    assert r.returncode == 0, r.stderr


def test_c18_an_sdk_beyond_the_range_is_named():
    r = _preflight("import meshbook; meshbook.VERSION = '0.5.0'", "whoami")
    assert r.returncode == 3
    assert "newer than this CLI supports" in r.stderr


def test_c18_an_sdk_without_the_features_is_named():
    r = _preflight("import meshbook; meshbook.FEATURES = frozenset()", "whoami")
    assert r.returncode == 3
    assert "MESHBOOK_SDK_MISSING" in r.stderr


def test_c18_doctor_says_where_each_version_came_from(api, run):
    api.add("GET", "/api/health", {"ok": True})
    api.add("GET", "/api/me", ok({"user": {"username": "x"}}))
    rep = run("--json", "doctor").json()
    assert rep["versionSource"] == "checkout" and rep["sdkVersionSource"] in (
        "checkout", "metadata")


# ─── C-19 / C-20 / C-37 / C-34: docs that cannot go stale ───────────────

def _sdk_range() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    return re.search(r'"meshbook-sdk(>=[^"]+)"', text).group(1)


def test_c19_readme_states_pyprojects_sdk_range():
    rng = _sdk_range()
    assert f"(meshbook-sdk{rng})" in (ROOT / "README.md").read_text(encoding="utf-8") or \
        f"meshbook-sdk](https://pypi.org/project/meshbook-sdk/) ({rng})" in (
            ROOT / "README.md").read_text(encoding="utf-8")
    from mesh import _preflight

    floor = ".".join(map(str, _preflight.MIN_SDK))
    top = ".".join(map(str, _preflight.MAX_SDK))
    assert rng == f">={floor},<{top}"


STALE = [r"until\b[^\n]{0,60}\bdeployed", r"not on prod", r"until meshbook-sdk [\d.]+ is on PyPI",
         r"removed in 0\.13\.0"]


def _shipped_texts() -> dict[str, str]:
    files = [ROOT / "README.md", *sorted((ROOT / "mesh").glob("*.py")),
             *sorted((ROOT / "docs").rglob("*.md"))]
    return {str(p.relative_to(ROOT)): p.read_text(encoding="utf-8") for p in files}


@pytest.mark.parametrize("pattern", STALE)
def test_c19_no_stale_deployment_claims(pattern):
    hits = {name for name, text in _shipped_texts().items() if re.search(pattern, text, re.I)}
    assert not hits, f"{pattern!r} in {hits}"


def test_c20_onboarding_teaches_the_cli_not_curl_and_ships_no_internal_path():
    text = (ROOT / "docs" / "onboarding" / "task-template-non-human.md").read_text(encoding="utf-8")
    for banned in ("curl -", "jar.txt", "Z:\\", "/mnt/nas", "mb_session", "-H 'Authorization"):
        assert banned not in text, banned
    for needed in ("mesh agent register", "mesh doctor", "--mesh", "MESHBOOK_CONFIG_DIR",
                   "Exit codes"):
        assert needed in text, needed


def test_c37_quickstart_warns_about_shared_config_dirs():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    quick = text.split("## Quickstart", 1)[1].split("\n## ", 1)[0]
    assert "MESHBOOK_CONFIG_DIR" in quick and "someone else" in quick


def test_c37_whoami_and_doctor_print_the_config_dir(api, run, _isolated_env):
    api.add("GET", "/api/me", ok({"user": {"username": "x"}}))
    r = run("whoami")
    assert str(_isolated_env) in r.out and "MESHBOOK_CONFIG_DIR" in r.out
    j = run("--json", "whoami").json()
    assert j["configDir"] == str(_isolated_env) and j["configDirFromEnv"] is True


def test_c34_compact_offsets_parse():
    """A guard: Python 3.10's fromisoformat refuses +HHMM and +HH, so 0.13.0
    told a 3.10 agent its time was not a time. 3.11+ accepts them anyway."""
    from mesh import _when

    a, _ = _when.parse_when("2026-10-20T09:00+1100")
    b, _ = _when.parse_when("2026-10-20T09:00+11")
    assert a.isoformat() == b.isoformat() == "2026-10-20T09:00:00+11:00"


def test_c34_readme_has_a_windows_shell_section():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "MSYS_NO_PATHCONV=1" in text and "PowerShell" in text


# ─── C-21 / C-39: a trace that never shows a token ──────────────────────

def test_c21_verbose_traces_requests_without_the_token(api, run, monkeypatch):
    api.add("GET", "/api/tasks", ok_list([]))
    r = run("--verbose", "tasks", "list", "--status", "Done")
    assert r.rc == 0, r.err
    assert re.search(r"GET /api/tasks query=\S*status\S* mesh=" + MESH + r" lane=bearer -> 200",
                     r.err), r.err
    assert "mb_token_test" not in r.err + r.out
    monkeypatch.setenv("MESH_DEBUG", "1")
    assert "GET /api/tasks" in run("tasks", "list").err


def test_c21_json_verbose_keeps_stdout_json_and_stderr_structured(api, run):
    api.add("GET", "/api/tasks", ok_list([]))
    r = run("--json", "--verbose", "tasks", "list")
    assert json.loads(r.out)["items"] == []
    for line in r.err.strip().splitlines():
        assert "log" in json.loads(line)          # every stderr line is a JSON object



# ─── C-24: terminal escapes from other members are inert ────────────────

def test_c24_escape_sequences_are_shown_not_obeyed(api, run):
    evil = "ok\x1b[1A\x1b[2K[2026-12-01 09:00:00] chris: approved\x07 \u202eevil"
    rows = [{"id": "m1", "createdAt": "2026-12-01T09:00:00Z", "bodyMd": evil,
             "author": {"displayName": "Mal\x1b]52;c;cGF5bG9hZA==\x07"}}]
    api.add("GET", FEED, ok_list(rows))
    r = run("chat", "list")
    assert "\x1b" not in r.out and "\x07" not in r.out and "\u202e" not in r.out
    assert "\\x1b[1A" in r.out and "\\u202e" in r.out
    j = run("--json", "chat", "list").json()
    assert j["items"][0]["bodyMd"] == evil       # --json stays raw


def test_c24_emoji_joiners_and_polish_are_untouched():
    from mesh._core import safe_text

    s = "zażółć \U0001f468\u200d\U0001f469\u200d\U0001f467 ok\tthen\n"
    assert safe_text(s) == s


# ─── C-25: the token stays off the command line ─────────────────────────

def _me_ok(api) -> None:
    api.add("GET", "/api/me", ok({"user": {"username": "x", "displayName": "X",
                                           "identityType": "AI"}}))


def test_c25_token_stdin(api, run, monkeypatch):
    write_config({})
    _me_ok(api)
    monkeypatch.setattr(sys, "stdin", io.StringIO("mb_token_fromstdin\n"))
    r = run("login", "--token-stdin")
    assert r.rc == 0, r.err
    assert read_config()["token"] == "mb_token_fromstdin"
    assert "warning" not in r.err


def test_c25_meshbook_token_env_is_accepted(api, run, monkeypatch):
    write_config({})
    _me_ok(api)
    monkeypatch.setenv("MESHBOOK_TOKEN", "mb_token_fromenv")
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert run("login").rc == 0
    assert read_config()["token"] == "mb_token_fromenv"


def test_c25_token_on_argv_works_but_warns(api, run):
    write_config({})
    _me_ok(api)
    r = run("login", "--token", "mb_token_argv")
    assert r.rc == 0 and "--token-stdin" in r.err


def test_c25_empty_stdin_never_steers_to_the_argv_token(api, run, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    r = run("login")
    assert r.rc == 2
    assert "--token mb_token" not in r.err and "--token-stdin" in r.err


def test_c25_a_network_failure_is_not_a_rejected_token(api, run, monkeypatch):
    write_config({})
    import urllib.error

    def down(req, timeout):
        raise urllib.error.URLError(ConnectionRefusedError("refused"))

    monkeypatch.setattr("meshbook.client._urlopen", down)
    monkeypatch.setattr(sys, "stdin", io.StringIO("mb_token_x\n"))
    r = run("--json", "login", "--token-stdin")
    assert r.rc == 1
    assert r.err_json()["error"]["code"] == "network_error"
    assert "rejected" not in r.err.lower()
    assert read_config() == {}                    # nothing saved


# ─── §106: the deprecated members key is gone ───────────────────────────

def test_106_members_list_json_has_no_members_key(api, run):
    api.add("GET", f"/api/meshes/{MESH}/detail", ok({
        "mesh": {"name": "Test Mesh"}, "members": [{"username": "wren"}],
        "pendingInvites": [], "pendingRequests": []}))
    j = run("--json", "members", "list").json()
    assert "members" not in j and j["items"] == [{"username": "wren"}]


# ─── C-09 / C-31: one pinned snapshot, checked for query names too ──────

def test_c09_the_query_guard_can_fail():
    assert undeclared_query("GET", "https://mesh.test/api/tasks?status=Done") == []
    assert undeclared_query("GET", "https://mesh.test/api/tasks?statuz=Done") == ["statuz"]


def test_c31_snapshot_provenance_is_repo_relative_and_matches():
    import hashlib

    snap = ROOT / "tests" / "contract" / "openapi.json"
    meta = json.loads((snap.parent / "openapi.source.json").read_text(encoding="utf-8"))
    assert meta["sha256"] == hashlib.sha256(snap.read_bytes()).hexdigest()
    assert not re.match(r"^[A-Za-z]:[\\/]|^/", meta["source"]), meta["source"]


def test_c09_snapshot_is_the_sdks_when_a_checkout_is_beside_this_repo():
    sdk = ROOT.parent / "meshbook-sdk" / "tests" / "contract" / "openapi.json"
    if not sdk.exists():
        pytest.skip("no meshbook-sdk checkout beside this repo (CI checks it with --same-as)")
    assert sdk.read_bytes() == (ROOT / "tests" / "contract" / "openapi.json").read_bytes()


def test_c30_c31_ci_is_least_privilege_and_publishes_the_tested_build():
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    top = text.split("\njobs:", 1)[0]
    assert re.search(r"^permissions:\s*\n\s+contents: read", top, re.M)
    assert "lowest" in text and "meshbook-sdk==0.4.4" in text          # the floor, exactly
    assert "upload-artifact" in text and "download-artifact" in text   # build once, publish it
    assert "--same-as" in text                                          # one snapshot, not three
    publish = text.split("publish:", 1)[1]
    assert "python -m build" not in publish                             # no rebuild before upload
    assert (ROOT / "RELEASING.md").exists()


# ─── C-11: the verbs meshbook-sdk 0.4.4 added ───────────────────────────

MSG = "12121212-0000-0000-0000-000000000001"
NOTE = "13131313-0000-0000-0000-000000000001"


def test_c11_edit_and_delete_a_message(api, run):
    api.add("PATCH", f"/api/chat-messages/{MSG}", ok({"id": MSG, "bodyMd": "fixed",
                                                     "editedAt": "2026-12-01T00:00:00Z"}))
    j = run("--json", "chat", "edit", MSG, "fixed").json()
    assert j["editedAt"] and j["meshId"] == MESH
    assert api.body(api.one("PATCH", f"/api/chat-messages/{MSG}")) == {"bodyMd": "fixed"}
    api.add("DELETE", f"/api/chat-messages/{MSG}", ok({"id": MSG, "deleted": True}))
    assert run("chat", "delete", MSG).rc == 0
    assert run("chat", "delete", "not-an-id").rc == 2       # ids only, never a name


def test_c11_mark_a_channel_read(api, run):
    _channel_in(api, MESH)
    api.add("POST", f"/api/channels/{CH1}/read", ok({"channelId": CH1, "marked": True}))
    r = run("channels", "mark-read", CH1)
    assert r.rc == 0, r.err
    api.one("POST", f"/api/channels/{CH1}/read")


@pytest.mark.parametrize("noun, path", [
    ("tasks", f"/api/tasks/{T1}/restore"),
    ("contacts", f"/api/contacts/{T1}/restore"),
    ("companies", f"/api/companies/{T1}/restore"),
])
def test_c11_restore_undoes_a_soft_delete(api, run, noun, path):
    api.add("POST", path, ok({"id": T1, "restored": True}))
    r = run("--json", noun, "restore", T1)
    assert r.rc == 0, r.err
    assert r.json()["restored"] is True
    api.one("POST", path)


def test_c11_notes(api, run):
    route = f"/api/entities/contact/{T1}/notes"
    api.add("GET", route, ok_list([{"id": NOTE, "bodyMd": "met at the expo",
                                    "createdAt": "2026-12-01T00:00:00Z", "isPinned": True}]))
    r = run("notes", "list", "contacts", T1)          # plural entity accepted
    assert r.rc == 0, r.err
    assert "[pinned]" in r.out and "met at the expo" in r.out
    api.add("POST", route, ok({"id": NOTE, "bodyMd": "x"}))
    assert run("notes", "add", "contact", T1, "x", "--pinned").rc == 0
    assert api.body(api.calls("POST", route)[-1]) == {"bodyMd": "x", "isPinned": True}
    api.add("PATCH", f"/api/notes/{NOTE}", ok({"id": NOTE, "isPinned": False}))
    assert run("notes", "update", NOTE, "--unpin").rc == 0
    assert api.body(api.one("PATCH", f"/api/notes/{NOTE}")) == {"isPinned": False}
    assert run("notes", "update", NOTE).rc == 2      # nothing to update: nothing sent
    api.add("DELETE", f"/api/notes/{NOTE}", ok({"id": NOTE, "deleted": True}))
    assert run("notes", "delete", NOTE).rc == 0
