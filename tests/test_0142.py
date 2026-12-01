"""0.14.2: `mesh dm mark-read USER`, and the unread chip on list views.

Reading a DM thread never marks it read (a GET writes nothing), and there was
no DM verb that did, so from the CLI a DM's unread count could only go up
(Rook, 02/12/2026). meshbook-sdk 0.4.5 added ``dms.mark_read``; this is its
verb. Separately, the server's channel and DM summaries carry the count as
``unread``, while 0.14.1 read only ``unreadCount``, so "(N unread)" never
showed in `channels list` or `dm list`.
"""
from __future__ import annotations

import pytest

from mesh import cli
from tests._fake import CH1, MESH, U1, ok, ok_list

ROOK = {"id": U1, "username": "rook", "displayName": "Rook"}


def _dm(api) -> None:
    api.add("GET", "/api/users", ok_list([ROOK]))
    api.add("POST", f"/api/meshes/{MESH}/dms/with/{U1}", ok({"id": CH1, "channelType": "dm"}))
    api.add("POST", f"/api/channels/{CH1}/read", ok({"channelId": CH1, "marked": True}))


def test_dm_mark_read_marks_the_dm_channel_and_names_the_user(api, run):
    _dm(api)
    r = run("dm", "mark-read", "@rook")
    assert r.rc == 0, r.err
    assert "Marked DM with Rook read" in r.out
    req = api.one("POST", f"/api/channels/{CH1}/read")
    assert api.header(req, "X-Active-Mesh-Id") == MESH
    api.one("POST", f"/api/meshes/{MESH}/dms/with/{U1}")     # the thread is opened first


def test_dm_mark_read_json_is_shaped_like_channels_mark_read(api, run):
    _dm(api)
    api.add("GET", f"/api/channels/{CH1}", ok({"id": CH1, "name": "general", "meshId": MESH}))
    dm = run("--json", "dm", "mark-read", "rook").json()
    chan = run("--json", "channels", "mark-read", CH1).json()
    assert dm["channelId"] == CH1 and dm["marked"] is True and dm["meshId"] == MESH
    assert set(dm) == set(chan)


def test_dm_mark_read_is_in_the_dm_help(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.build_parser().parse_args(["dm", "--help"])
    assert exc.value.code == 0
    out = " ".join(capsys.readouterr().out.split())        # argparse wraps by width
    assert "mark-read WRITE: mark your DM thread with a user read up to now" in out


def test_dm_list_shows_the_servers_unread_count(api, run):
    api.add("GET", f"/api/meshes/{MESH}/dms",
            ok_list([{"id": CH1, "partner": {"displayName": "Rook"}, "unread": 3}]))
    assert "Rook  (3 unread)" in run("dm", "list").out


def test_channels_list_shows_the_servers_unread_count(api, run):
    api.add("GET", f"/api/meshes/{MESH}/channels",
            ok_list([{"id": CH1, "name": "general", "channelType": "group", "unread": 3}]))
    assert "#general  (3 unread)" in run("channels", "list").out


def test_unread_count_falls_back_to_unreadcount_and_hides_zero(api, run):
    api.add("GET", f"/api/meshes/{MESH}/channels", ok_list([
        {"id": CH1, "name": "old", "channelType": "group", "unreadCount": 2},
        {"id": "c2", "name": "quiet", "channelType": "group", "unread": 0, "unreadCount": 5},
    ]))
    out = run("channels", "list").out
    assert "#old  (2 unread)" in out
    assert "quiet  (" not in out          # `unread` wins when present, even at 0
