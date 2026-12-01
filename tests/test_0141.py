"""0.14.1: a chat read SAYS its order (Rook, 01/12/2026).

0.14.0 corrected `channels read` and `dm read` to oldest first. A reader who
still took items[0] as the current message would fail silently, so the JSON
envelope now names the order and the newest row, found by its createdAt.
"""
from __future__ import annotations

from tests._fake import MESH, U1, ok, ok_list

FEED = f"/api/entities/mesh/{MESH}/chat"
CH1 = "11111111-2222-4333-8444-555555555555"


def _msgs(*stamps: str) -> list[dict]:
    return [{"id": f"m{i}", "createdAt": t, "bodyMd": f"msg {i}", "authorName": "a"}
            for i, t in enumerate(stamps)]


def test_chat_list_names_its_order_and_its_newest_row(api, run):
    api.add("GET", FEED, ok_list(_msgs("2026-10-19T08:00:00+00:00", "2026-10-19T09:00:00Z"), total=2))
    env = run("--json", "chat", "list", "--limit", "2").json()
    assert env["order"] == "oldest_first"
    assert env["newestId"] == "m1" and env["newestAt"] == "2026-10-19T09:00:00Z"
    assert env["items"][-1]["id"] == env["newestId"]


def test_newest_is_read_from_the_times_not_from_position(api, run):
    """Red case: the server hands the page over newest FIRST. Whatever the
    client does with the order, newestId must still be the 10:00 row; a
    position-based answer (items[-1] of the raw page) would say m2."""
    rows = _msgs("2026-10-19T10:00:00+00:00", "2026-10-19T09:00:00+00:00", "2026-10-19T08:00:00+00:00")
    api.add("GET", FEED, ok_list(rows, total=3))
    env = run("--json", "chat", "list", "--limit", "3").json()
    assert env["newestId"] == "m0" and env["newestAt"] == "2026-10-19T10:00:00+00:00"
    assert env["items"][-1]["id"] == "m0"          # the SDK sorts; the field agrees with it


def test_dm_read_names_its_order(api, run):
    api.add("GET", "/api/users", ok_list([{"id": U1, "username": "sam", "displayName": "Sam"}]))
    api.add("POST", f"/api/meshes/{MESH}/dms/with/{U1}", ok({"id": CH1}))
    api.add("GET", f"/api/channels/{CH1}/messages",
            ok_list(_msgs("2026-10-19T08:00:00+00:00", "2026-10-19T09:30:00+00:00"), total=2))
    env = run("--json", "dm", "read", "sam").json()
    assert env["order"] == "oldest_first" and env["newestId"] == "m1"


def test_an_empty_read_has_null_newest(api, run):
    api.add("GET", FEED, ok_list([], total=0))
    env = run("--json", "chat", "list").json()
    assert env["order"] == "oldest_first"
    assert env["newestId"] is None and env["newestAt"] is None


def test_offset_listings_carry_no_order_key(api, run):
    """The key belongs to the time-paged chat reads only."""
    api.add("GET", "/api/tasks", ok_list([]))
    assert "order" not in run("--json", "tasks", "list").json()


def test_newest_helper_ignores_position_and_unreadable_times():
    from mesh._core import _newest

    rows = [{"id": "late", "createdAt": "2026-10-19T10:00:00Z"},
            {"id": "bad", "createdAt": "not a time"},
            {"id": "early", "createdAt": "2026-10-19T08:00:00+00:00"},
            {"id": "none"}]
    assert _newest(rows)["id"] == "late"          # first by position, last by time
    assert _newest([{"id": "x"}]) is None
    # 20:00 at +11:00 is 09:00 UTC: earlier than 10:00Z although the text sorts later
    assert _newest([{"id": "a", "createdAt": "2026-10-19T10:00:00Z"},
                    {"id": "b", "createdAt": "2026-10-19T20:00:00+11:00"}])["id"] == "a"
