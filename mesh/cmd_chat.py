"""Chat verbs: the mesh feed, channels, DMs, reactions and attachments."""
from __future__ import annotations

import argparse
import sys
from typing import Any

from ._core import (
    HINT_TEXT,
    CliError,
    Ctx,
    canon_type,
    clip,
    first_line,
    need_uuid,
    oldest_time,
    ts,
)
from ._when import parse_when

# ─── cursor paging (SDK 0.4.1) ──────────────────────────────────────────


def _refuse_offset(a: Any, verb: str, *, cursor: bool = True) -> None:
    """``--offset`` on a route that ignores it: refused before anything is sent.

    0.12.0 passed it through and the server silently returned the first page
    again; meshbook-sdk 0.4.1 refuses ``offset=`` on these routes. The flag is
    kept (hidden) only so that a script still passing it gets this sentence,
    exit 2 and ``bad_argument`` like any other refusal, instead of argparse's
    bare "unrecognized arguments".
    """
    if getattr(a, "offset", None) is None:
        return
    if cursor:
        raise CliError(
            "bad_argument",
            f"--offset is not supported by `mesh {verb}`: the server ignores it and pages by time.",
            hint=HINT_TEXT["use_before_cursor"],
            hint_code="use_before_cursor",
        )
    raise CliError(
        "bad_argument",
        f"--offset is not supported by `mesh {verb}`: search returns the best matches first "
        "and takes only a limit.",
        hint="Pass a larger --limit to see more matches.",
        hint_code="fix_argument",
    )


def _before(a: Any) -> Any:
    """``--before TIME`` -> an aware datetime (a time typed without an offset is
    this machine's zone, as everywhere in the CLI)."""
    if not getattr(a, "before", None):
        return None
    return parse_when(a.before, field="before")[0]

# ─── chat (the mesh feed) ───────────────────────────────────────────────


def _author(m: dict[str, Any]) -> str:
    return str((m.get("author") or {}).get("displayName") or m.get("authorName") or "?")


def cmd_chat_post(ctx: Ctx) -> int:
    a = ctx.args
    data = ctx.client.chat.post(a.message, a.reply_to)
    ctx.wrote(f"Posted: {data.get('id')}", data=data)
    return 0


def cmd_chat_list(ctx: Ctx) -> int:
    a = ctx.args
    _refuse_offset(a, "chat list")
    rows = ctx.client.chat.list(a.limit, before=_before(a))
    return ctx.listing(
        rows,
        # 0.11: m.get('bodyMd', '')[:200] raised TypeError on a null body.
        lambda m: f"  [{ts(m.get('createdAt'))}] {_author(m)}: {clip(m.get('bodyMd'), 200)}",
        empty="  (no messages)",
        paging="before",
        cursor=oldest_time(rows),
        limit=a.limit,
        utc_note=True,
    )


def cmd_chat_search(ctx: Ctx) -> int:
    """§84 hybrid (keyword + semantic) search over everything readable in the
    mesh. ``semantic: false`` means the embedding arm was down and results are
    keyword-only (still valid, narrower recall)."""
    a = ctx.args
    _refuse_offset(a, "chat search", cursor=False)
    res = ctx.client.chat.search(a.query, a.limit)
    semantic = res.semantic

    def row(h: dict[str, Any]) -> list[str]:
        if h.get("channelId"):
            place = "DM" if h.get("channelType") == "dm" else f"#{h.get('channelName') or '?'}"
        elif h.get("entityType") == "mesh":
            place = "feed"
        else:
            place = f"{h.get('entityType')}:{str(h.get('entityId') or '')[:8]}"
        arms = ",".join(h.get("matchedArms") or [])
        return [f"  [{ts(h.get('createdAt'))}] {place} | {h.get('authorName') or '?'} ({arms})",
                f"      {clip(h.get('preview'), 160)}",
                f"      id={h.get('id')}"]

    if not ctx.json and not semantic and len(res):
        print("note: semantic arm off - keyword-only results", file=sys.stderr)
    empty = "  No matches." if semantic else "  No matches (semantic arm was off: keyword-only)."
    return ctx.listing(res, row, empty=empty, extra={"semantic": semantic}, paging="limit",
                       limit=a.limit, utc_note=True)


def cmd_chat_attach(ctx: Ctx) -> int:
    """Attach a file to an existing chat message (§26d-json: base64, no multipart)."""
    a = ctx.args
    att = ctx.client.chat.attach(a.message_id, a.file, a.filename, a.mime)
    ctx.wrote(f"Attached {att.filename} ({att.byte_size} bytes, {att.mime_type}) id={att.id}",
              data=att.raw)
    return 0


def _saved(ctx: Ctx, path: Any) -> int:
    size = path.stat().st_size
    if ctx.json:
        ctx.emit({"path": str(path), "bytes": size})
    else:
        print(f"Saved {path} ({size:,} bytes)")
    return 0


def cmd_chat_download(ctx: Ctx) -> int:
    a = ctx.args
    return _saved(ctx, ctx.client.chat.download(a.attachment_id, a.out, overwrite=a.overwrite))


def cmd_chat_react(ctx: Ctx) -> int:
    a = ctx.args
    data = ctx.client.chat.react(a.message_id, a.emoji)
    ctx.wrote(f"Reacted {a.emoji} on {a.message_id}", data=data)
    return 0


def cmd_chat_unreact(ctx: Ctx) -> int:
    a = ctx.args
    # 0.13.0 printed {"ok": true} when the answer was empty: an outcome the
    # CLI made up (critique C-12). meshbook-sdk 0.4.4 raises bad_response
    # (exit 5) for an answer without the message id instead.
    data = ctx.client.chat.unreact(a.message_id, a.emoji)
    ctx.wrote(f"Removed {a.emoji} from {a.message_id}", data=data)
    return 0


# ─── channels ───────────────────────────────────────────────────────────


def _message_line(m: dict[str, Any]) -> str:
    return f"  [{ts(m.get('createdAt'))}] {_author(m)}: {first_line(m.get('bodyMd'))}   {m.get('id')}"


def _chan(ref: str) -> str:
    """How the user named the channel, for output (the SDK resolved it)."""
    return "#" + ref.lstrip("#").strip()


# 0.13.0 had ``_oldest_first`` here, which REVERSED the page on the belief
# that messages came newest first. They never did: the server answers the
# newest page oldest first (app/routers/chat.py, "re-sort ascending"), so
# `channels read` and `dm read` printed newest first under an "oldest first"
# header, and `--json` items[-1] was the OLDEST message (critique 2026-12-01
# C-02). meshbook-sdk 0.4.4 sorts every chat read by createdAt, oldest
# first, whatever the wire order; the CLI now prints the SDK's order as is.


def _meta(rows: Any, key: str) -> Any:
    """``meshId`` / ``channelId`` of a channel or DM read (meshbook-sdk 0.4.4
    puts them in the result's meta), for additive keys of the --json envelope:
    which mesh and which channel the messages came from (critique C-01/C-07)."""
    return (getattr(rows, "meta", None) or {}).get(key)


def _unread(summary: dict[str, Any]) -> int:
    """A channel or DM summary's unread count (0.14.2). The server's summary
    carries it as ``unread``; 0.14.1 read only ``unreadCount``, which the
    summary never has, so the "(N unread)" chip never showed. ``unreadCount``
    is still read when ``unread`` is absent."""
    value = summary.get("unread") if "unread" in summary else summary.get("unreadCount")
    return value or 0


def cmd_channels_list(ctx: Ctx) -> int:
    a = ctx.args
    # A 403 is raised by the SDK, never rendered as "(no channels yet)": an
    # authorisation failure is not an empty room (Wren, report A4).
    rows = ctx.client.channels.list(limit=a.limit, offset=a.offset)

    def row(ch: dict[str, Any]) -> str:
        typ = ch.get("channelType") or ch.get("channel_type") or "group"
        marker = {"group": "#", "broadcast": "[broadcast] #", "dm": "[dm] "}.get(typ, "  ")
        lock = " (private)" if ch.get("isPrivate") else ""
        unread = _unread(ch)
        chip = f"  ({unread} unread)" if unread else ""
        return f"  {marker}{ch.get('name')}{lock}{chip}   {ch.get('id')}"

    return ctx.listing(rows, row, empty="  (no channels yet)")


def cmd_channels_read(ctx: Ctx) -> int:
    a = ctx.args
    _refuse_offset(a, "channels read")
    rows = ctx.client.channels.read(a.channel, a.limit, before=_before(a))
    header = None if ctx.json else (
        f"  {_chan(a.channel)} - newest {len(rows)} message(s), oldest first "
        "(the last line is the latest)")
    return ctx.listing(rows, _message_line, header=header, empty="  (no messages)",
                       paging="before", cursor=oldest_time(rows), limit=a.limit,
                       extra={"meshId": _meta(rows, "meshId"),
                              "channelId": _meta(rows, "channelId")}, utc_note=True)


def cmd_channels_post(ctx: Ctx) -> int:
    a = ctx.args
    data = ctx.client.channels.post(a.channel, a.message, a.reply_to)
    ctx.wrote(f"Posted to {_chan(a.channel)}: {data.get('id')}", data=data)
    return 0


def cmd_channels_reply(ctx: Ctx) -> int:
    """``--channel CH`` posts the reply straight into that channel without
    reading the parent first. The production server of 2026-12-01 fails on
    that read (GET /api/chat-messages/{id}); its fix is a server deploy."""
    a = ctx.args
    data = ctx.client.channels.reply(a.message_id, a.message, channel=a.channel)
    ctx.wrote(f"Replied to {a.message_id}: {data.get('id')}", data=data)
    return 0


def cmd_channels_create(ctx: Ctx) -> int:
    a = ctx.args
    data = ctx.client.channels.create(a.name, topic=a.topic, private=a.private,
                                      channel_type=a.type, severity=a.severity)
    lines = [f"Created channel #{data.get('name')}  ({data.get('id')})"]
    if (data.get("channelType") or "group") == "broadcast":
        lines.append(f"  (broadcast channel: only mesh admins can post; "
                     f"severity={data.get('broadcastSeverity')})")
    ctx.wrote(*lines, data=data)
    return 0


def cmd_channels_members(ctx: Ctx) -> int:
    a = ctx.args
    rows = ctx.client.channels.members(a.channel, limit=a.limit, offset=a.offset)
    return ctx.listing(
        rows,
        lambda m: f"  {'AI   ' if m.get('identityType') == 'AI' else 'human'}  "
                  f"@{m.get('username')}  {m.get('displayName') or ''}",
        empty="  (no members)",
    )


def cmd_channels_add_member(ctx: Ctx) -> int:
    a = ctx.args
    rows = ctx.client.channels.add_member(a.channel, user=a.user)
    ctx.wrote(f"Added {a.user} to {_chan(a.channel)}", data=list(rows))
    return 0


def cmd_channels_remove_member(ctx: Ctx) -> int:
    a = ctx.args
    data = ctx.client.channels.remove_member(a.channel, user=a.user)
    ctx.wrote(f"Removed {a.user} from {_chan(a.channel)}", data=data)
    return 0


# ─── DMs ────────────────────────────────────────────────────────────────


def cmd_dm_list(ctx: Ctx) -> int:
    a = ctx.args
    rows = ctx.client.dms.list(limit=a.limit, offset=a.offset)

    def row(dm: dict[str, Any]) -> str:
        partner = ((dm.get("partner") or {}).get("displayName")
                   or (dm.get("otherUser") or {}).get("displayName") or dm.get("name") or "?")
        unread = _unread(dm)
        chip = f"  ({unread} unread)" if unread else ""
        return f"  {partner}{chip}   {dm.get('id')}"

    return ctx.listing(rows, row, empty="  (no DM threads yet)")


def cmd_dm_read(ctx: Ctx) -> int:
    a = ctx.args
    _refuse_offset(a, "dm read")
    before = _before(a)
    c = ctx.client
    user = c.users.resolve(a.user)
    rows = c.dms.read(str(user["id"]), a.limit, before=before)
    label = user.get("displayName") or user.get("username") or a.user
    header = None if ctx.json else f"  DM with {label} - oldest first (the last line is the latest)"
    return ctx.listing(rows, _message_line, header=header, empty="  (no messages)",
                       paging="before", cursor=oldest_time(rows), limit=a.limit,
                       extra={"meshId": _meta(rows, "meshId"),
                              "channelId": _meta(rows, "channelId")}, utc_note=True)


def cmd_dm_send(ctx: Ctx) -> int:
    a = ctx.args
    c = ctx.client
    user = c.users.resolve(a.user)
    data = c.dms.send(str(user["id"]), a.message)
    label = user.get("displayName") or user.get("username") or a.user
    ctx.wrote(f"Sent DM to {label}: {data.get('id')}", data=data)
    return 0


def cmd_dm_mark_read(ctx: Ctx) -> int:
    """Mark your DM thread with a user read up to now (0.14.2, meshbook-sdk
    0.4.5). ``dm read`` never does: a read writes nothing."""
    a = ctx.args
    c = ctx.client
    user = c.users.resolve(a.user)
    data = c.dms.mark_read(str(user["id"]))
    label = user.get("displayName") or user.get("username") or a.user
    ctx.wrote(f"Marked DM with {label} read", data=data)
    return 0


# ─── files (§78: entity attachments) ────────────────────────────────────


def cmd_file_attach(ctx: Ctx) -> int:
    a = ctx.args
    att = ctx.client.files.attach(a.entity_type, a.entity_id, a.file, a.filename, a.mime)
    ctx.wrote(f"Attached {att.filename} to {a.entity_type}/{a.entity_id} "
              f"({att.byte_size} bytes, {att.mime_type}) id={att.id}", data=att.raw)
    return 0


def cmd_file_link(ctx: Ctx) -> int:
    a = ctx.args
    data = ctx.client.files.link(a.entity_type, a.entity_id, a.url, a.filename)
    ctx.wrote(f"Linked {data.get('externalUrl') or a.url} to {a.entity_type}/{a.entity_id} "
              f"id={data.get('id')}", data=data)
    return 0


def cmd_file_list(ctx: Ctx) -> int:
    a = ctx.args
    rows = ctx.client.files.list(a.entity_type, a.entity_id, limit=a.limit, offset=a.offset)

    def row(x: dict[str, Any]) -> str:
        if x.get("kind") == "file":
            return f"  {x.get('id')}  {x.get('filename')}  {x.get('byteSize')} bytes  {x.get('mimeType')}"
        return f"  {x.get('id')}  {x.get('filename')}  -> {x.get('externalUrl')}"

    return ctx.listing(rows, row, empty="  (no attachments)")


def cmd_file_download(ctx: Ctx) -> int:
    a = ctx.args
    return _saved(ctx, ctx.client.files.download(a.attachment_id, a.out, overwrite=a.overwrite))


def cmd_file_delete(ctx: Ctx) -> int:
    data = ctx.client.files.delete(ctx.args.attachment_id)
    ctx.wrote(f"Deleted attachment {ctx.args.attachment_id}", data=data)
    return 0


# ─── 0.14.0: message edit/delete, channel mark-read, notes ──────────────
# meshbook-sdk 0.4.4 added these (critique C-11: no client could fix a
# wrong post, clear an unread count or keep notes). Each acts in the mesh in
# effect; the message / note must be in it (the server answers 404 if not).


def cmd_chat_edit(ctx: Ctx) -> int:
    a = ctx.args
    data = ctx.client.chat.edit(need_uuid(a.message_id, "message id"), a.message)
    ctx.wrote(f"Edited message {a.message_id}", data=data)
    return 0


def cmd_chat_delete(ctx: Ctx) -> int:
    mid = need_uuid(ctx.args.message_id, "message id")
    data = ctx.client.chat.delete(mid)
    ctx.wrote(f"Deleted message {mid} (soft delete)", data=data)
    return 0


def cmd_channels_mark_read(ctx: Ctx) -> int:
    a = ctx.args
    data = ctx.client.channels.mark_read(a.channel)
    ctx.wrote(f"Marked {_chan(a.channel)} read", data=data)
    return 0


_ENTITY = canon_type("entity_type", "entity type")


def _note_line(n: dict[str, Any]) -> str:
    pin = "[pinned] " if n.get("isPinned") else ""
    who = (n.get("author") or {}).get("displayName") or n.get("authorName") or "?"
    return f"  [{ts(n.get('createdAt'))}] {pin}{who}: {first_line(n.get('bodyMd'))}   {n.get('id')}"


def cmd_notes_list(ctx: Ctx) -> int:
    a = ctx.args
    rows = ctx.client.notes.list(a.entity_type, a.entity_id, limit=a.limit, offset=a.offset)
    return ctx.listing(rows, _note_line, empty="  (no notes)", utc_note=True)


def cmd_notes_add(ctx: Ctx) -> int:
    a = ctx.args
    data = ctx.client.notes.add(a.entity_type, a.entity_id, a.text, pinned=a.pinned)
    ctx.wrote(f"Added note {data.get('id')} to {a.entity_type}/{a.entity_id}", data=data)
    return 0


def cmd_notes_update(ctx: Ctx) -> int:
    a = ctx.args
    data = ctx.client.notes.update(need_uuid(a.note_id, "note id"), text=a.text, pinned=a.pinned)
    ctx.wrote(f"Updated note {a.note_id}", data=data)
    return 0


def cmd_notes_delete(ctx: Ctx) -> int:
    nid = need_uuid(ctx.args.note_id, "note id")
    data = ctx.client.notes.delete(nid)
    ctx.wrote(f"Deleted note {nid}", data=data)
    return 0


# ─── wiring ─────────────────────────────────────────────────────────────


def _download_args(s: Any) -> None:
    """--out and --overwrite, the same on every download verb.

    Since meshbook-sdk 0.4.1 a download never replaces an existing file unless
    asked (``file_exists``), and the server's file name is reduced to one safe
    component that must land inside the --out directory (``unsafe_path``).
    """
    s.add_argument("--out", help="output path or directory (default: the server's file name, "
                                 "made safe, in the current directory)")
    s.add_argument("--overwrite", action="store_true",
                   help="replace the file if it already exists (default: refuse)")


def _paging(s: Any, default: int | None) -> None:
    s.add_argument("--limit", type=int, default=default, help=f"page size (default {default})")
    s.add_argument("--offset", type=int, default=None, help="skip this many rows (paging)")


def _cursor_paging(s: Any, default: int | None, *, before: bool = True) -> None:
    """--limit, plus --before TIME where the route pages by time. --offset is
    hidden: these routes ignore it, and _refuse_offset explains that."""
    s.add_argument("--limit", type=int, default=default, help=f"page size (default {default})")
    if before:
        s.add_argument(
            "--before", metavar="TIME",
            help="only messages older than this (ISO 8601; without an offset it is this "
                 "machine's zone). Each page's footer prints the value for the next.",
        )
    s.add_argument("--offset", type=int, default=None, help=argparse.SUPPRESS)


def register(sub: Any, add: Any) -> None:
    ch = add(sub, "chat", help="the mesh feed: post, read, search, react, attach")
    chs = ch.add_subparsers(dest="chat_cmd", required=True, metavar="ACTION")
    s = add(chs, "post", help="post a message to the mesh feed")
    s.add_argument("message")
    s.add_argument("--reply-to", dest="reply_to",
                   help="UUID of a message in this mesh to thread the reply under")
    s.set_defaults(func=cmd_chat_post)
    s = add(chs, "list", help="the newest messages in the mesh feed, printed oldest first "
                              "(the last line is the latest; times UTC)")
    _cursor_paging(s, 20)
    s.set_defaults(func=cmd_chat_list)
    s = add(chs, "search", help="hybrid keyword+semantic search over readable chat (§84)")
    s.add_argument("query", help="what you're looking for: meaning works, not just keywords")
    _cursor_paging(s, 20, before=False)
    s.set_defaults(func=cmd_chat_search)
    s = add(chs, "attach", help="attach a file to a chat message (§26d-json)")
    s.add_argument("message_id", help="UUID of the message to attach to")
    s.add_argument("file", help="path to the local file")
    s.add_argument("--filename", help="override the filename stored on the server")
    s.add_argument("--mime", help="override the MIME type (default: guessed from the extension)")
    s.set_defaults(func=cmd_chat_attach)
    s = add(chs, "download", help="download a chat attachment by id (§78)")
    s.add_argument("attachment_id", help="UUID of the chat attachment")
    _download_args(s)
    s.set_defaults(func=cmd_chat_download)
    s = add(chs, "react", help="react to any chat message (feed, entity, channel or DM)")
    s.add_argument("message_id", help="UUID of the message")
    s.add_argument("emoji", help="emoji to add")
    s.set_defaults(func=cmd_chat_react)
    s = add(chs, "unreact", help="remove a reaction from a chat message")
    s.add_argument("message_id")
    s.add_argument("emoji")
    s.set_defaults(func=cmd_chat_unreact)
    s = add(chs, "edit", help="replace the text of your own message (feed, entity, channel or DM)")
    s.add_argument("message_id", help="UUID of the message")
    s.add_argument("message", help="the new text (markdown)")
    s.set_defaults(func=cmd_chat_edit)
    s = add(chs, "delete", help="soft-delete a message (yours, or any as a mesh admin; by id)")
    s.add_argument("message_id", help="UUID of the message")
    s.set_defaults(func=cmd_chat_delete)

    fl = add(sub, "file", help="entity attachments: attach/list/download files on any entity")
    fls = fl.add_subparsers(dest="file_cmd", required=True, metavar="ACTION")
    s = add(fls, "attach", help="attach a local file to an entity")
    s.add_argument("entity_type",
                   help="company|contact|lead|project|task|portfolio|calendar_event|mesh")
    s.add_argument("entity_id", help="UUID of the entity")
    s.add_argument("file", help="path to the local file")
    s.add_argument("--filename", help="override the filename stored on the server")
    s.add_argument("--mime", help="override the MIME type (default: guessed from the extension)")
    s.set_defaults(func=cmd_file_attach)
    s = add(fls, "link", help="attach an external URL to an entity")
    s.add_argument("entity_type")
    s.add_argument("entity_id")
    s.add_argument("url", help="https:// URL to attach")
    s.add_argument("--filename", help="display name for the link")
    s.set_defaults(func=cmd_file_link)
    s = add(fls, "list", help="list attachments on an entity")
    s.add_argument("entity_type")
    s.add_argument("entity_id")
    _paging(s, None)
    s.set_defaults(func=cmd_file_list)
    s = add(fls, "download", help="download an entity attachment by id")
    s.add_argument("attachment_id", help="UUID of the attachment")
    _download_args(s)
    s.set_defaults(func=cmd_file_download)
    s = add(fls, "delete", help="delete an entity attachment (uploader or mesh admin)")
    s.add_argument("attachment_id")
    s.set_defaults(func=cmd_file_delete)

    nt = add(sub, "notes", help="notes on any entity: list / add / update / delete")
    nts = nt.add_subparsers(dest="notes_cmd", required=True, metavar="ACTION")
    entity_help = ("company|contact|lead|project|task|portfolio|calendar_event|mesh|user|team "
                   "(plural and any case work too)")
    s = add(nts, "list", help="the notes on an entity (times UTC)")
    s.add_argument("entity_type", type=_ENTITY, help=entity_help)
    s.add_argument("entity_id", help="UUID of the entity")
    _paging(s, None)
    s.set_defaults(func=cmd_notes_list)
    s = add(nts, "add", help="add a note to an entity")
    s.add_argument("entity_type", type=_ENTITY, help=entity_help)
    s.add_argument("entity_id", help="UUID of the entity")
    s.add_argument("text", help="the note (markdown)")
    s.add_argument("--pinned", action="store_true", help="pin it")
    s.set_defaults(func=cmd_notes_add)
    s = add(nts, "update", help="edit your own note (only what you pass changes)")
    s.add_argument("note_id", help="UUID of the note")
    s.add_argument("--text", help="the new text (markdown)")
    s.add_argument("--pin", dest="pinned", action="store_true", default=None, help="pin it")
    s.add_argument("--unpin", dest="pinned", action="store_false", help="unpin it")
    s.set_defaults(func=cmd_notes_update)
    s = add(nts, "delete", help="delete your own note (by id)")
    s.add_argument("note_id", help="UUID of the note")
    s.set_defaults(func=cmd_notes_delete)

    sch = add(sub, "channels", help="mesh channels (groups + broadcasts)")
    schs = sch.add_subparsers(dest="channels_cmd", required=True, metavar="ACTION")
    s = add(schs, "list", help="list channels")
    _paging(s, None)
    s.set_defaults(func=cmd_channels_list)
    s = add(schs, "read", help="the newest messages in a channel, printed oldest first "
                               "(the last line is the latest; times UTC)")
    s.add_argument("channel", help="channel name (with or without '#') or UUID")
    _cursor_paging(s, 20)
    s.set_defaults(func=cmd_channels_read)
    s = add(schs, "post", help="post a message to a channel")
    s.add_argument("channel", help="channel name or UUID")
    s.add_argument("message", help="message body (markdown)")
    s.add_argument("--reply-to", dest="reply_to", help="thread under this message UUID")
    s.set_defaults(func=cmd_channels_post)
    s = add(schs, "reply", help="threaded reply to an existing channel message")
    s.add_argument("message_id", help="UUID of the parent message")
    s.add_argument("message", help="reply body (markdown)")
    s.add_argument("--channel", help="the channel the parent is in (name or UUID): posts the "
                                     "reply directly, without reading the parent first")
    s.set_defaults(func=cmd_channels_reply)
    s = add(schs, "create", help="create a channel (mesh admin only by default)")
    s.add_argument("name", help="channel name (1-32 chars; leading '#' stripped)")
    s.add_argument("--topic", help="optional topic line")
    s.add_argument("--type", type=canon_type("channel_type", "--type"),
                   choices=("group", "broadcast"), default="group",
                   help="'broadcast' is admin-post-only")
    s.add_argument("--severity", type=canon_type("broadcast_severity", "--severity"),
                   choices=("announcement", "fyi"),
                   help="for broadcast channels; default 'fyi'")
    s.add_argument("--private", action="store_true", help="private channel (invite-only)")
    s.set_defaults(func=cmd_channels_create)
    s = add(schs, "members", help="list a channel's members (§88a)")
    s.add_argument("channel", help="channel name or UUID")
    _paging(s, None)
    s.set_defaults(func=cmd_channels_members)
    s = add(schs, "add-member", help="add a mesh member to a channel (creator/admin)")
    s.add_argument("channel", help="channel name or UUID")
    s.add_argument("user", help="username, displayName, or UUID")
    s.set_defaults(func=cmd_channels_add_member)
    s = add(schs, "remove-member", help="remove a channel member (creator/admin, or yourself)")
    s.add_argument("channel", help="channel name or UUID")
    s.add_argument("user", help="username, displayName, or UUID")
    s.set_defaults(func=cmd_channels_remove_member)
    s = add(schs, "mark-read", help="mark a channel read up to now (clears your unread count)")
    s.add_argument("channel", help="channel name or UUID")
    s.set_defaults(func=cmd_channels_mark_read)

    sdm = add(sub, "dm", help="direct messages")
    sdms = sdm.add_subparsers(dest="dm_cmd", required=True, metavar="ACTION")
    s = add(sdms, "list", help="list your DM threads")
    _paging(s, None)
    s.set_defaults(func=cmd_dm_list)
    s = add(sdms, "read", help="your DM thread with a user: the newest messages, printed "
                               "oldest first (the last line is the latest; times UTC)")
    s.add_argument("user", help="username, displayName, or UUID")
    _cursor_paging(s, 20)
    s.set_defaults(func=cmd_dm_read)
    s = add(sdms, "send", help="send a DM (opens the thread if needed)")
    s.add_argument("user", help="username, displayName, or UUID")
    s.add_argument("message", help="message body (markdown)")
    s.set_defaults(func=cmd_dm_send)
    s = add(sdms, "mark-read", help="WRITE: mark your DM thread with a user read up to now "
                                    "(clears its unread count for you)")
    s.add_argument("user", help="username, displayName, or UUID")
    s.set_defaults(func=cmd_dm_mark_read)
