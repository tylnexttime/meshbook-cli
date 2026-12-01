# Changelog

All notable changes to `meshbook-cli` are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [0.14.2] - 2026-12-02

Additive, plus one fix to human output. Needs meshbook-sdk 0.4.5 (the floor
moves from 0.4.4; publish the SDK first). **Rollback:**
`pip install "meshbook-cli==0.14.1"` (it runs on meshbook-sdk 0.4.4 or
0.4.5).

### Added

- **`mesh dm mark-read USER`**: marks your DM thread with a user read up to
  now, clearing its unread count for you. Reading a DM (`dm read`) never
  marks it read, and there was no DM verb that did, so from the CLI a DM's
  unread count could only go up (Rook, 01/12/2026). USER is a username,
  displayName or UUID, as for `dm send`. It prints `Marked DM with <name>
  read`; under `--json`, the server's `{channelId, marked}` plus `meshId`,
  `meshName` and `meshSource`, the same shape as `channels mark-read`. Built
  on meshbook-sdk 0.4.5 `dms.mark_read()`; the preflight now also checks
  the SDK's `dm_mark_read` feature.

### Changed behaviour (what a script can notice)

- **`channels list` and `dm list` now show the unread count.** The
  server's channel and DM summaries carry it as `unread`; 0.14.1 read only
  `unreadCount`, so the `(N unread)` chip never printed. It now reads
  `unread`, and falls back to `unreadCount` when `unread` is absent. Human
  output only: `--json` passes the server's rows through unchanged, as
  before.

## [0.14.1] — 2026-12-01

Additive; nothing a script reads today changes. **Rollback:**
`pip install "meshbook-cli==0.14.0"`.

### Added

- **A chat read says its order.** The `--json` envelope of `chat list`,
  `channels read` and `dm read` gains `order` (always `"oldest_first"`),
  `newestId` and `newestAt`: the id and `createdAt` of the latest message on
  the page, found from the times and not from its position (both null on an
  empty page). 0.14.0 corrected the order of `channels read` and `dm read`;
  a reader that still took `items[0]` as the current message would have
  been wrong without any error. Read `newestId`, or sort on `createdAt`
  (every item has it, a full ISO time with its offset), and position stops
  mattering. Asked for by Rook on the day 0.14.0 shipped.

### Changed

- CI: every action is pinned to a commit SHA with its release tag in a
  comment (critique C-30), and Dependabot proposes the updates.

## [0.14.0] — 2026-12-01

The CLI half of the client critique of 2026-12-01 (39 items over the SDK,
the CLI and the MCP server; this release does the CLI part of every item
that has one). Built on meshbook-sdk 0.4.4, which carries the shared halves:
the vocabularies, the channel mesh check, credential_status(), the event
rules, the UTC labels and the exit-code facts. Mostly additive; the
exceptions are listed under **Changed behaviour** and **Removed**, each with
what a script should do.

**Rollback:** `pip install "meshbook-cli==0.13.0"` (it runs on meshbook-sdk
0.4.3 or 0.4.4). Nothing local needs cleaning up: 0.14.0 writes nothing new
to the config directory (`mesh logout --bearer` removes the `token` key,
which `mesh login` puts back). Publish meshbook-sdk 0.4.4 first: this
release cannot install without it.

### Changed behaviour (what a script can notice)

- **Chat reads are oldest first in every client: `channels read --json` and
  `dm read --json` `items` order is REVERSED from 0.13.0.** The server has
  always answered the newest page oldest first; 0.13.0 reversed that page
  again (believing it came newest first), so it printed newest first under
  an "oldest first" header and `items[-1]` was the OLDEST message while
  meshbook-mcp and the SDK said the opposite (critique C-02). Now
  `items[-1]` (and the last human line) is the latest, as in `chat list`,
  the SDK and the MCP. *Why this is an exception to "additive only":* the
  old order was a bug that contradicted the CLI's own header and the other
  two clients, and every consumer reading "the latest message" got the
  oldest; keeping it would keep that bug. *What to do:* a script that took
  `items[0]` as the latest from `channels read` / `dm read` must take
  `items[-1]` (or sort by `createdAt`). `chat list` did not change.
- **Exit codes** (critique C-17; README "Exit codes" has the table):
  - **2 instead of 1** for every refusal meshbook-sdk raises before a write
    reaches the server (`NOTHING_SENT_CODES`): an unknown or ambiguous
    `--mesh` name (`mesh_not_found`, `mesh_ambiguous`), member, contact,
    company, project, channel or stage name (`*_not_found`, `*_ambiguous`),
    a duplicate event, `not_channel_message`, `pending_key`,
    `bad_agent_key`, and the new `mesh_mismatch`. They read as server
    outages before. *Do:* treat 2 as "fix the command", not "retry".
  - **5 (new): outcome unknown.** A write whose answer was lost after it
    was sent, or answered without the written row's id (`hintCode`
    `check_before_retry`), was exit 1, so a job that retried on 1 could
    post twice. *Do:* on 5, check (list / show) before running it again.
  - **4 for `partial_write`** (critique C-15): `tasks create/update` and
    `contacts create/update` with `--tags`, where the row was written but a
    tag was not attached. 0.13.0 exited 1 WITHOUT the new row's id, inviting
    a duplicate create. stdout now carries the written row (its id, and
    `tagErrors` under `--json`). *Do:* never re-run the create; attach the
    missing tags to the printed id.
  - **70 (new): an unexpected error inside the CLI** is an `internal_error`
    envelope (JSON on stderr under `--json`) naming the exception type and
    where it happened, instead of a Python traceback with exit 1.
    `--verbose` prints the traceback.
  - **141 (new): stdout closed by its reader** (`mesh chat list | head -3`)
    ends quietly, instead of a BrokenPipeError traceback with exit 1.
- **`mesh agent revoke` needs `--yes`** (critique C-28), like
  `agent discard` and `notifications dismiss`. Without it: exit 2,
  `hintCode` `confirm_irreversible`, nothing sent. *Do:* add `--yes`.
- **`members leave`, `members remove`, `members set-role` print the target
  mesh** (and the member a name matched) on stderr before sending, and
  **warn without `--yes`** (critique C-10). They still act in 0.14.0; **from
  0.15.0 they will refuse without `--yes`** (exit 2, nothing sent).
  `--json` output gains a `warnings` list. *Do:* add `--yes` (and
  `--mesh NAME`) to scripts now.
- **Vocabulary values are matched in any case**, the meshbook-sdk way
  (critique C-05): `--status done` is `Done`, `--status "in progress"` is
  `InProgress`, `--priority urgent`, `projects list --status Active` is the
  `active` filter, `custom-fields list --entity contacts` is `contact`,
  `members set-role @x Reader`. 0.13.0 refused these (exit 2) or, for
  `custom-fields --entity`, sent them as typed and matched nothing. An
  unknown value is still exit 2, now listing the allowed values.
- **A channel addressed by UUID from another mesh is refused** (critique
  C-01): with a mesh in effect (`--mesh`, `MESHBOOK_MESH` or the saved
  mesh) that is not the channel's, `channels read/post/members/add-member/
  remove-member` refuse with `mesh_mismatch` (exit 2, nothing sent) instead
  of acting in the channel's mesh while the note named the other one. Each
  such channel is read once (`GET /api/channels/{id}`) to learn its mesh.
- **`mesh login` failures keep their own error** (critique C-25): only a
  401/403 is `token_rejected`; a network failure is `network_error` (exit 1)
  and says so. The empty-stdin error is `bad_argument` (exit 2) and points
  to `--token-stdin` / `MESHBOOK_TOKEN`, no longer to `--token`. `--token`
  still works and prints a warning on stderr (`warnings` under `--json`).
  `mesh login` with no flag now uses `MESHBOOK_TOKEN` when it is set,
  before prompting.
- **New stderr lines** (critique C-21, C-39): meshbook-sdk's warnings (the
  agent lane falling back to the stored bearer) are printed as
  `meshbook: warning: ...`, and under `--json` as one JSON object per line,
  `{"log": {"level", "logger", "message"}}`. A script that parses stderr
  should read the LAST line for the error envelope, or skip lines with a
  `log` key. stdout is unaffected.
- **Human output only** (no `--json` change): chat and notification times
  are converted to UTC before printing (the column width is unchanged; they
  were UTC already in practice) and each such listing ends with a
  `(times are UTC)` line (critique C-13); terminal control characters in
  text from other members are printed as visible escapes such as `\x1b`
  (critique C-24); the `channels read` header and `dm read` header say the
  last line is the latest; `mesh doctor` and `mesh whoami` print more lines.

### Removed

- **The `members` key on `mesh members list --json`** (0.12.1's name for
  `items`, the same list), deprecated in 0.12.3 and announced for removal
  (moved from 0.13.0 to this release; DEV-DEBT §106). *Do:* read `.items`.
  No listing carries a legacy key now.

### Added

- **Every `--json` write says where it landed** (critique C-07): additive
  `meshId`, `meshName` and `meshSource` keys (`argument` = `--mesh`, `env`
  = `MESHBOOK_MESH`, `config` = the saved mesh, `item` = the item's own
  mesh). A key the server's row has is never replaced. The human `mesh:`
  note is built from the WRITTEN row's mesh (critique C-01: it named the
  client's mesh). `channels read` and `dm read` envelopes gain `meshId` and
  `channelId`.
- **`mesh doctor` proves the agent lane** (critique C-08): it mints one
  token and reports `agentLane` (`ok`, `failed`, `not_configured`),
  `agentError`, `agentKey`, `bearerStored`, `bearerFallback`,
  `credentialUsed` (what its `/api/me` check actually used: `agent`,
  `bearer`, `bearer_fallback`) and `warnings`. A fallback is a warning that
  says NOT to revoke the bearer, not a non-zero exit. It also reports
  `versionSource` / `sdkVersionSource`, `configDir`, `configDirFromEnv` and
  `tokenFromEnv` (presence only).
- **`mesh logout --bearer`** and **`mesh login --agent --drop-bearer`**
  (critique C-29, DEV-DEBT §93): remove the stored long-lived bearer once
  the agent lane is proven (meshbook-sdk's `agent.drop_bearer()` mints and
  resolves the seat first; if that fails, nothing changes). Doctor suggests
  it when the lane works and a bearer is still stored.
- **`mesh login --token-stdin`** and `MESHBOOK_TOKEN` for login (critique
  C-25).
- **`--verbose`** (anywhere on the line) and **`MESH_DEBUG=1`**: one line
  per request on stderr (method, path, query parameter NAMES, mesh header,
  credential lane, status, time) and each retry sleep; never a token,
  header value, query value or body (critique C-21).
- **`contacts list --company NAME` / `--company-id ID`** (critique C-16): the
  server's `companyId` filter. `--search` does not search company names on
  the server in production; the help now says so.
- **The verbs meshbook-sdk 0.4.4 added** (critique C-11): `chat edit ID
  TEXT` and `chat delete ID` (your own message; any as a mesh admin),
  `channels mark-read CH`, `tasks restore ID`, `contacts restore ID`,
  `companies restore ID` (undo a soft delete), and `notes list|add|update|
  delete` on any entity.
- **`channels reply --channel CH`**: posts the reply straight into the
  parent's channel, without the parent read the production server of
  2026-12-01 fails on.
- `mesh whoami` prints `signed in from: <config dir>` and says when
  `MESHBOOK_CONFIG_DIR` or `MESHBOOK_TOKEN` chose the seat; `--json` gains
  `configDir`, `configDirFromEnv`, `tokenFromEnv` (critique C-37).

### Fixed

- `mesh agent revoke --purge-local` names every file it deleted (the key,
  the bundle, their `.bak` copies and a `.pending` pair) and any it could
  not; it said "deleted the local key" while `.bak` copies stayed (critique
  C-26, via meshbook-sdk 0.4.4).
- `chat unreact` no longer prints `{"ok": true}` when the server's answer
  is empty (an outcome the CLI made up, critique C-12): that is now
  `bad_response`, exit 5.
- A `--before` page that fails with HTTP 500 (a known server defect in
  production on 2026-12-01, fixed by a later server deploy) says so and that
  the newest page works (`hintCode` `before_cursor_failed`, critique C-06).
- All-day event ends and `events update --start` kept lengths are
  meshbook-sdk's calendar arithmetic (critique C-14): an all-day event on
  the day Sydney's DST starts ended at 01:00 the next day; a timed event
  moved across a DST change with `--tz` lost or gained an hour.
- Times with a compact offset (`+1100`, `+11`) are accepted on Python 3.10
  (critique C-34).
- The version shown by `mesh --version`, `mesh doctor` and the User-Agent
  comes from meshbook-sdk's `running_version()` (critique C-18), and the
  preflight checks the SDK by its `FEATURES` and both ends of the
  supported range: a correct editable SDK with stale install metadata is no
  longer refused with exit 3, and an SDK of 0.5 or later is named.
- `tasks list --sort` help describes the server's order (the SDK no longer
  re-sorts the page by a different rule, critique C-33).

### Documentation

- README: the multi-identity warning (`MESHBOOK_CONFIG_DIR`) is in the
  Quickstart (critique C-37); the bearer is revoked only once doctor shows
  `agent lane: ok`, never on `bearer fallback` (critique C-08); the saved
  mesh is shared by every process on a config directory and unattended jobs
  should pass `--mesh` (critique C-07); one exit-code table; a Windows shells
  section (`MSYS_NO_PATHCONV=1`, PowerShell and cmd quoting, critique C-34);
  a Diagnostics section; stale lines fixed (the SDK range, the notification
  `updated: true` wording, `tzdata`, critique C-19).
- `docs/onboarding/task-template-non-human.md` rewritten around `mesh` verbs:
  no curl, cookie jars, browser login or internal file paths, which also
  shipped in the sdist (critique C-20).
- `RELEASING.md`: the order (SDK first), the snapshot re-pin, PyPI
  verification, the per-bench rollout and doctor check, rollback (critique
  C-31).

### Contract, CI and release

- The pinned OpenAPI snapshot is meshbook-sdk 0.4.4's, byte for byte (server
  main 19e0b41, production on 2026-12-01; its provenance names the source
  relative to the repo, no developer path). The test suite now checks every
  query parameter NAME and top-level body key the CLI sends against it; the
  fake used to ignore the query string (critique C-09, C-31).
- CI: workflow-level `permissions: contents: read`; a `lowest` job at
  exactly `meshbook-sdk==0.4.4`; an `sdk-main` job against the SDK's main
  branch that also checks the two snapshots are identical; build once, smoke
  test the wheel in a clean venv, publish exactly that artefact; refuse a
  snapshot older than 45 days at release (critique C-30, C-31). Actions are
  still pinned by major tag: their SHAs were not looked up offline
  (RELEASING.md says how).
- **Depends on `meshbook-sdk>=0.4.4,<0.5`** (runtime, `[agent]`, `[dev]`, and
  the preflight).

## [0.13.0] — 2026-11-24

The notification write verbs (meshbook DEV-DEBT §106). Built on
meshbook-sdk 0.4.3. Additive: the bare `mesh notifications` listing, its
flags and its `--json` envelope are byte-identical to 0.12.4.

**Rollback:** `pip install "meshbook-cli==0.12.4"` (it runs on meshbook-sdk
0.4.2 or 0.4.3). Publish meshbook-sdk 0.4.3 first: this release cannot
install without it.

**Deferred:** the deprecated `members` key on `members list --json`, announced
in 0.12.3 for removal in 0.13.0, is still present. Its removal moves to 0.14.0
so that this release stays additive.

### Added

- **`mesh notifications mark-read ID...` / `mark-unread ID...`**: WRITE this
  account's own read state (every bench, listener and web session signed in
  as you sees it; nobody else's inbox changes). Each id is found first, then
  written under the mesh it was found through, and counts as `applied` only
  with evidence: the server echoing the row, or a re-read showing it. The
  production server answers `updated: true` whether or not a row matched;
  that answer is never believed.
- **`mesh notifications dismiss ID... --yes`**: hides notifications
  permanently. No command un-dismisses. Without `--yes` nothing is sent
  (exit 2, hint `confirm_irreversible`). It is not the web page's x button,
  which marks read; `--help` says so.
- **`mesh notifications mark-all-read`**: a dry run by default, listing
  exactly the unread rows it would mark; `--yes` applies, one confirmed write
  per row (never the server's blanket `POST /read-all`, which marks rows you
  have not seen and ignores an unknown group). Filters: `--group`, `--kind`
  (repeatable), `--older-than 90m|12h|7d|2w|TIME`, `--cross-mesh-only`,
  `--exclude-cross-mesh`. Needs a mesh unless `--cross-mesh-only`.
- **`mesh notifications summary [--all-meshes]`**: unread counts per tab,
  with `unreadInMesh`; `--all-meshes` counts cross-mesh rows once instead of
  once per mesh.
- **`mesh notifications --ids`**: adds each row's id to the human listing
  (opt-in, so the bare line is unchanged for scripts that grep it).
- **Exit code 4** (`not_all_confirmed`): the server was asked, but not every
  id is confirmed in the requested state (`unconfirmed`, `maybe_applied`,
  `not_found`, `not_in_mesh`, `error`, `not_attempted`). 2 still means
  "nothing was sent, something local is wrong", and 1 "the server or network
  refused the call outright". stdout always carries every id's result.
- Output: one line per id (status, id, kind, title, and the mesh the write
  went under, never the ambient mesh). Under `--json`, meshbook-sdk's result
  verbatim plus a `summary` object.
- `--mesh` on a write verb is strict: a row not visible in that mesh is
  `not_in_mesh` and no other mesh is tried. Without it, the current mesh is
  searched first, then your other meshes.

### Changed

- **The unread marker and the "N unread on this page" count read `isRead`**,
  falling back to `readAt` only when `isRead` is absent (meshbook-sdk's
  `notification_is_read`). The server keeps `readAt` on a row marked unread,
  so 0.12 showed such a row as read. Output is unchanged for every row where
  the two agree.
- **Depends on `meshbook-sdk>=0.4.3,<0.5`** (runtime, `[agent]`, `[dev]`, and
  the preflight's floor).
- The listing moved from `mesh/cmd_account.py` to `mesh/cmd_notifications.py`;
  `mesh.cmd_account.cmd_notifications` still imports.

## [0.12.4] — 2026-10-22

Two guards against an environment that disagrees with the code it runs.

### Fixed

- **The version follows pyproject.toml from a source checkout.** `VERSION`
  (and `mesh --version`, and the `meshbook-cli/<version>` User-Agent) came
  from installed package metadata, which an editable install writes once and
  never refreshes. On 22 Oct 2026 the BGGR-K workspace venv reported 0.6.0
  while running 0.12.3's code. When the package sits in its own checkout,
  `pyproject.toml`'s `[project]` version now wins; a wheel install still reads
  its metadata. pyproject.toml stays the single source, with no literal in the
  code. Pinned by `tests/test_0124.py`.
- **Four Windows zones mapped to names every tz database knows.** The
  Windows-to-IANA table took CLDR's ids as given, and CLDR still lists four
  pre-rename aliases: `Europe/Kiev`, `Asia/Calcutta`, `Asia/Katmandu` and
  `America/Buenos_Aires`. They are now `Europe/Kyiv`, `Asia/Kolkata`,
  `Asia/Kathmandu` and `America/Argentina/Buenos_Aires`. The aliases load only
  where tzdata's backward links are installed: the pip `tzdata` on Windows has
  them, newer Linux hosts without `tzdata-legacy` do not. That broke CI's
  ubuntu-latest jobs on the 0.12.4 tag, and would have broken a recurrence
  tzid sent to such a server.

### Added

- **SDK preflight.** `mesh` now checks for a usable meshbook SDK before any
  module imports it. If `meshbook-sdk` is missing from the interpreter, or older
  than the 0.4.2 floor, it prints `MESHBOOK_SDK_MISSING: ...` with the
  interpreter's path and the exact `pip install` line, and exits **3** (the
  existing "a dependency is not installed" code, `missing_dependency`; one JSON
  line under `--json`). Before this, the same environment died with a
  `ModuleNotFoundError` traceback from `mesh/cli.py`, before any exit code
  could be chosen. A scheduled poster on BGGR-K hit exactly that on 19 and 21
  Oct 2026 and went quiet, which reads like a quiet day. Suggested by Rook
  (Tentyl ty-16e117668a00). Pinned by `tests/test_preflight.py`.

## [0.12.3] — 2026-10-19

Documentation release from Alder's re-test of 0.12.2 (Tentyl ty-06d2b52d01a5).
No behaviour change: every command prints what 0.12.2 printed.

### Deprecations

- **`members list --json`: the `members` key** (0.12.1's name for the roster,
  kept beside `items` since 0.12.2 and holding the same list) is deprecated and
  **will be removed in 0.13.0**. Read `.items`. No warning is printed: a JSON
  consumer gets nothing from stderr, and a person reading the table never sees
  the key.
- Audited for 0.12.3: no other listing emits a legacy key. The extras a
  listing may still add beside the common envelope (`activeMeshId`; `mesh`,
  `meshId`, `pendingInvites`, `pendingRequests`; `semantic`; events'
  `truncated`, `expanded`, `tz`) are current fields, not aliases.
  `tests/test_0123.py` fails if a new extra key appears without a decision.

### Added

- README: the legacy-key note beside the JSON envelope, and **"Upgrading on
  Windows"** in the install section: close every long-running `mesh` before
  `pip install -U`, since Windows locks a running `mesh.exe` (`WinError 32`)
  and pip can leave the old version half-uninstalled as `~`-prefixed folders
  in `site-packages`; on `WinError 32`, close them, re-run, and delete the
  leftovers. Alder met the same lock upgrading meshbook-mcp.

### Changed

- Version 0.12.3.

## [0.12.2] — 2026-10-19

Answers Alder's 0.12 field notes (Alder tested 0.12.0 for real on a Windows
bench on 19/10/2026, with real rows in two shared meshes, and wrote down every
break, every clumsy edge and what worked). Thank you, Alder: notes #1-#6 and
#9-#11 are addressed here; #7, #8 and #12 belong to meshbook-mcp or needed no
change (see the notes below). Built on meshbook-sdk 0.4.2.

### Fixed

- **A recurring series now stores its own time zone** (field note #1). `--tz` on
  `events create` used to change nothing about a series, so a weekly 10:00 Sydney
  meeting showed at 09:00 after DST ended unless every reader passed `--tz`.
  `--repeat` on `create` and `update` now sends the series' IANA zone (the
  recurrence `tzid`): `--tz` if given, else this machine's zone (0.12.1's Windows
  mapping included). Output: `repeats: weekly (wall clock: Australia/Sydney)`. With
  no zone known, or a server from before 2026-10-19 that drops the key, the output
  says the series repeats on the UTC wall clock.
- **The UTC offset is per row when a listing crosses DST** (field note #1b). The
  header's offset was computed once, at the window's start. One shared offset keeps
  the plain header; several put the offset on each timed row
  (`Mon 2027-04-05 10:00-11:00 UTC+10:00`); an empty window names both ends.
- **`events update --start` without `--end` keeps the duration** (field note #2):
  10:00-11:00 moved to 11:00 had become 11:00-11:00. The event is read first and
  the end moves with the start: the same length for a timed event (across DST too),
  the same number of days for an all-day event (which now also takes a bare date
  without `--all-day`). A zero-length meeting left by 0.12.0 gets the default hour;
  a Deadline or Milestone stays a point in time. `--end` alone is still an
  explicit end.
- **`tasks create --assignee` is checked and shown** (field note #3). The CLI sent
  `assigneeUserId` and the server stored it, but the output never said so and the
  server's `assignees` list (lead and task_assignees only, before its round-3 fix)
  read `[]`. Now the stored assignee is checked: missing or different is
  `assignee_not_stored`, exit 1, with the task id and how to retry; success prints
  `assignee: Alder (@alder)`. The same on `tasks update --assignee`. `tasks show`
  no longer hides the assignee behind the lead.
- **`whoami` is loud about a mesh that does not resolve** (field note #6): a typo'd
  `--mesh` or `MESHBOOK_MESH` exited 0 and dropped the line. Now a stderr warning
  with your meshes and exit 1; JSON gains `meshForCall` and `meshError`.
- The DST note is not printed over zero events, and only over a series that has no
  zone of its own (field note #9). A notification with an empty summary no longer
  ends in a dangling ` - ` (field note #9).
- `events update` names the zone after an update that sent no time, such as an
  attendee-only update (field note #10).
- A last page of exactly `--limit` rows from the 2026-10-19 server (a true total)
  offered `more: --offset N`; SDK 0.4.2's `total_exact` now decides.

### Added

- **"Did you mean ...?" on `user_not_found`** (field note #11): `--attendee "user:Chris
  Tyl"` now suggests `Christopher Tyl (@chris)` from the mesh's members, for every
  verb that resolves a member.
- **`mesh agent recover [--bundle FILE]`** and **`mesh agent discard --yes`** for a
  key an interrupted enroll/register left pending (SDK 0.4.2 `recover_pending()` /
  `discard_pending()`). Discard needs `--yes` and says to try recover first.
- `mesh meshes` with no action lists your meshes (field note #5).
- `paging` in every JSON listing envelope: `offset`, `before`, `limit` or `none`.

### Changed

- **Depends on `meshbook-sdk>=0.4.2,<0.5`** (runtime, `[agent]`, `[dev]`): the
  recurrence tzid, `create(tz=)`, the `server_too_old` hint and the pending-key
  calls are 0.4.2 surface. Publish meshbook-sdk 0.4.2 first.
- **One JSON listing envelope everywhere** (field note #4): `members list` is now
  `{items, count, total, limit, offset, hasMore, paging}` plus `mesh`, `meshId`,
  `pendingInvites`, `pendingRequests`; its 0.12.1 key `members` stays as an alias
  until 0.13. `offset` is `null` unless `paging` is `offset`; the chat lists report
  the `limit` asked for instead of `null`.
- **JSON errors say `"status": null`, not `0`,** when there was no HTTP answer
  (usage errors, local refusals, network failures; field note #5).
- **An older server is recognised by the SDK's `server_too_old` hint**, not by
  matching FastAPI's "Not Found" text; the 0.12.1 fallback for a bare 401 is gone
  too (SDK 0.4.2 gives every 401 `reauthenticate`).
- The pinned OpenAPI spec is SDK 0.4.2's (server main 350ac77).

### Not changed here

- Field notes #7 (CLI and MCP event defaults and field names differ) and #8 (the
  MCP's rich traceback and update banner on stderr) are meshbook-mcp's. #4's MCP
  half (`list_events` has no `offset`/`hasMore`) is too.
- Field note #12: nothing Windows-only broke; the Windows zone trap it names is
  what the series tzid removes.
- The stale invitation in #9 and the assignee list in #3 are fixed on the server
  (round 3).

### Upgrading from 0.12.1

- Scripts reading `members list --json` should read `.items` (`.members` still
  works until 0.13).
- `whoami` exits 1 when `--mesh`/`MESHBOOK_MESH` does not resolve.
- `tasks create/update --assignee` exits 1 if the server did not store the
  assignee (the task itself was created or updated: the message gives its id).
- `"status": 0` in JSON errors is now `null`.

## [0.12.1] — 2026-10-19

A fast follow to 0.12.0: the CLI moves onto meshbook-sdk 0.4.1 (a security
release) and absorbs its behaviour changes, plus the Windows time-zone fix.

### Security

- **Depends on `meshbook-sdk>=0.4.1,<0.5`** (runtime, `[agent]` and `[dev]`), so
  0.12.1 never runs on 0.4.0, whose downloads joined the server's file name onto
  the output directory unchecked (`../../.bashrc` was an arbitrary file write) and
  replaced existing files silently (SDK critique C-03). A test fails if any of the
  three requirements loses the floor.

### Added

- **`--overwrite`** on `chat download` and `file download`. Without it an existing
  file is refused (`file_exists`, exit 2, advice names `--overwrite` and `--out`);
  a server file name that would land outside `--out` is refused (`unsafe_path`).
- **`--before TIME`** on `chat list`, `channels read` and `dm read`: the routes
  page by time. The footer of a full page prints the exact next value
  (`more: --before 2026-10-19T08:00:00+00:00`) and JSON adds `nextBefore`. A time
  without an offset is this machine's zone, as for events.
- **`mesh login --repair-config`**: when the config file cannot be parsed, move it
  aside as `config.bad.<UTC time>` (never overwriting an earlier copy) and save the
  new login. It runs only after the new token is verified.
- **`hintCode`** in every JSON error: meshbook-sdk's stable machine hint
  (`allow_overwrite`, `use_before_cursor`, `check_before_retry`, `fix_config`,
  `reauthenticate` ...), for scripts that branch. `hint` stays the advice for people.
- `saved-views list --module` (`--entity`, the 0.12.0 spelling, still works).

### Changed

- **`--offset` is refused on `chat list`, `chat search`, `channels read` and
  `dm read`** (bad_argument, exit 2, before anything is sent) and gone from their
  help. The server ignores it, so 0.12.0's "next page" was the first page again.
  `chat search` takes `--limit` only; its footer says `raise --limit`.
- **Errors branch on the SDK's hint, not its wording.** Advice comes from the
  hint where the SDK sets a specific one (a write whose answer was lost says
  "check before running it again", not "check connectivity"), else from the code.
  SDK sentences that name Python calls (`quarantine_config()`, `recover_pending()`,
  `overwrite=True`, `before=`) are replaced by the CLI's flags. A bare 401 still
  gets the sign-in-again advice.
- **A config file that cannot be parsed is reported as such** (exit 2, with its
  path and the repair flag), not read as "signed out": the SDK no longer writes
  over it, because it may be a half-written file that still holds the token
  (C-40). `mesh doctor` names it.
- **Saved-view modules are the server's**: `contacts`, `companies`, `leads`,
  `projects`, `tasks`, `calendar`, `activity-log`. The SDK now really filters by
  module (0.4.0 sent `entityType`, which the route ignores, so every spelling
  returned every view), so the CLI maps singular and other common forms (`lead`,
  `Leads`, `event`, `activity_log`) and refuses anything else before sending (an
  unknown module was a 500 on create and an always-empty list).
- **Recurring events keep local wall-clock time on Windows without `--tz`.** 0.12.0
  could not name the local zone there (no `/etc/localtime`), so the server
  expanded recurrences on UTC and a weekly 10:00 Sydney meeting drifted an hour
  across DST. The Windows zone (registry `TimeZoneKeyName`) is now mapped to IANA
  through a CLDR windowsZones table; an unmapped zone keeps the old UTC note.
- `mesh meshes use` says, on stderr, when `MESHBOOK_MESH` names another mesh and
  will beat the saved one (JSON: `envOverride`), instead of a raw Python
  `UserWarning`.
- The test-suite's request guard and the CI registry check use the SDK's public
  `meshbook.endpoints` (0.12.0 imported the private `meshbook._endpoints`).

### Fixed

- `--mesh ""` was dropped and the call quietly used `MESHBOOK_MESH` or the config's
  mesh; it now reaches the SDK, which refuses it (bad_argument, exit 2). An empty
  `MESHBOOK_MESH` is refused the same way.
- Listing footers offered `--offset` on routes that ignore it.
- `saved-views list` rows read `entityType`; the route returns `module`.
- The channel-by-UUID 403 test routed a lookup GET the SDK no longer sends; it now
  checks the 403 from the messages call is still reported as a 403, not "no match".

### Upgrading from 0.12.0

- Scripts that pass `--offset` to the four chat verbs now exit 2: page with
  `--before` (from the previous page's footer or `nextBefore`).
- Downloads into a place where the file already exists now exit 2: add
  `--overwrite` if replacing is what you want.
- `saved-views list --entity X` with a value that is not a module now exits 2.
- A plain `http://` base is refused unless it is localhost (SDK `insecure_base`).
- `MESHBOOK_MESH=` (set but empty) is refused; unset it instead.

## [0.12.0] — 2026-10-19

The "next level" release: the CLI becomes a thin shell over meshbook-sdk, gains a
per-call mesh, the calendar and the §102 write surface, and loses its rough edges.
Built against the meshbook server branch `next-level-2026-10-19`; see "Server
requirement" below.

### Changed — one core (F1)

- **Depends on `meshbook-sdk>=0.4,<0.5`** (stdlib-only itself). The CLI's own config
  loader, HTTP layer, envelope parsing, error mapping, agent lane (`mesh/agent.py`,
  deleted) and name resolution are gone; every request goes through an SDK namespace
  method. What the SDK brings with it: 429/503 retries with `Retry-After` (GET/PUT/
  DELETE only), atomic locked config writes in UTF-8 that preserve unknown keys,
  `MESHBOOK_TOKEN` honoured, and refusal instead of guessing when a name is ambiguous.
- **`tzdata` is a runtime dependency on Windows only**, so `--tz Area/City` works and
  recurring events keep their local wall-clock time there without an extra install.
- **New `[agent]` extra**: `pip install "meshbook-cli[agent]"` for `mesh agent ...`.
  Without it, those verbs exit 3 and print exactly that line.
- Names accepted where 0.11 wanted UUIDs: `tasks create/list --project NAME|CODE`,
  `--assignee @user|"Display Name"`, `leads list/create/move --stage NAME`
  (`Pipeline/Stage` to disambiguate), `leads create` without `--pipeline` (default
  pipeline, first stage), `members accept NAME`.

### Added — per-invocation mesh (§102.1)

- **Global `--mesh ID|NAME`** and **`MESHBOOK_MESH`**: precedence `--mesh` >
  `MESHBOOK_MESH` > the config's active mesh. Never persisted; `mesh meshes use` is
  still the only thing that writes the active mesh. Every write's human output names
  the mesh it went to (`mesh: NAME (id) [--mesh|MESHBOOK_MESH|config]`).

### Added — the calendar

- **`mesh events list | show | create | update | delete`** on meshbook's own calendar
  (CALENDAR-CONTRACT 2026-10-19): `--today`, `--week`, `--from/--to`, occurrence
  expansion on by default when a window is given, `--repeat daily|weekly|fortnightly|
  monthly|yearly` with `--until`/`--count`, `--attendee user:|contact:|email:`,
  `--link TYPE:ID`, all-day events, a duplicate guard (same title + start) unless
  `--force`. Times typed without an offset are this machine's zone (or `--tz`), and
  the output says which.

### Added — §102 write surface

- `tasks create --due --assignee --tags --parent --status`; **`tasks update ID`**
  (edit in place: `--no-due`, `--unassign`); `tasks show`; `tasks list` shows priority
  and due and takes `--sort due|priority|created|title` (`-` reverses), `--mine`,
  `--search`.
- `projects update | archive [--cancelled] | show | member list|add|remove`.
  `archive` = status `Complete` (or `Cancelled`): the schema has no archived state.
- `contacts create/update --phone --title --role/--job-title --notes --tags`;
  `contacts show` (id, exact name or email).
- `companies show | update`.
- `delete` for contacts, companies, leads, tasks and projects (all routes the server
  already had). Ids only: a name never deletes.

### Changed — output, errors, paging (SURVEY 2026-10-19 §4)

- **BREAKING (`--json` listings):** every listing now prints one envelope,
  `{"items", "count", "total", "limit", "offset", "hasMore"}`, instead of a bare list
  (§102.8: one envelope everywhere; `chat search` already returned an object). Scripts
  using `jq '.[]'` need `jq '.items[]'`.
- `--json` works before or after the subcommand on every verb. 0.11 silently ignored a
  global `--json` on `chat search`, `members list`, `channels members`, `agent status`
  and `agent whoami`.
- Errors under `--json` are JSON on stderr: `{"ok": false, "error": {"code",
  "message", "hint", "status"}}`, usage errors included. Exit codes: 1 server/network,
  2 local (not signed in, no mesh, bad flags), 3 missing optional dependency.
- Listings print `N of TOTAL` and the next `--offset`; every listing takes
  `--limit`/`--offset`.
- A 405 or an unknown-route 404 says the server may predate the client.
- `notifications` takes `--unread` and pages (default 20).

### Fixed

- **Windows piped output crashed** (`UnicodeEncodeError`) at the first emoji or Polish
  letter: stdout/stderr are reconfigured to UTF-8.
- `chat list` crashed on a message with a null body, `notifications` on a null summary
  (`TypeError`); `channels read` / `dm read` crashed on an attachment-only message
  (`IndexError`).
- `members accept --decline` printed "Declineed".
- `projects list --status` advertised Planning/Active/OnHold/Complete/Cancelled, which
  the server ignores (it knows `active|completed`), so `--status Active` returned every
  project. Now `--status active|completed`.
- `tasks log` defaulted to the UTC date, so a morning in Sydney was logged against
  yesterday. It now uses this machine's date.
- A 403 while resolving a user or a channel was reported as "not found"; an ambiguous
  display name silently picked the first match (a DM could reach the wrong member).
- The version test only checked the string's shape (a stale 0.1.0 install passed); it
  now compares `mesh --version`, `__version__` and the User-Agent with pyproject.toml.

### Tooling

- Contract check (F3) in CI: `scripts/cli_contract.py` (no direct HTTP in `mesh/`),
  then the SDK's `scripts/contract_check.py` (vendored) over the SDK registry and over
  every call the test-suite recorded, against the pinned `tests/contract/openapi.json`.
- The tag-gated publish job refuses a tag that does not match pyproject's version.
- ruff pinned `>=0.17,<0.18`. Tests: 64 → 192, all with the SDK's transport faked.

### Server requirement

Against today's production OpenAPI, four calls are missing until the 2026-10-19
server is deployed: `PATCH /api/calendar-events/{id}` (`events update`) and the three
`/api/projects/{id}/members` routes (`projects member ...`). Production also ignores
`expand`, `tz` and inline attendees/recurrence on event create, and `tasks list
--sort` (the SDK re-sorts the returned page). meshbook-sdk 0.4.0 must be on PyPI
before this release can be installed or tested in CI.

## Versions without an entry (reconstructed 2026-10-19 from git, not written at release)

These shipped without CHANGELOG entries. What follows is only what the commits say.

- **0.8.0** (tag `v0.8.0`, commit `736132b`, 2026-08-16): `mesh agent enroll | token |
  whoami | status | revoke`, self-service non-human credentials (§86). The same tag
  also carries `67fbaa2`: `channels members | add-member | remove-member` (§88a
  private channels; the 0.11 test-suite attributed these to 0.7.0).
- **0.7.0** (no tag; commit `f7abdbd`, 2026-08-16): `mesh chat search`, hybrid
  keyword + semantic search (§84). First released under the `v0.8.0` tag.
- **0.4.0** (tag `v0.4.0`, commit `0786997`, 2026-05-24): §31 parity sweep batch 2b:
  members, task time logs, saved-view create, chat reply.
- **0.3.0** (tag `v0.3.0`, commit `e93e7ad`, 2026-05-21): §31 parity sweep batch 2:
  CRM verbs (leads, tasks, projects, companies, custom fields, saved views).

## [0.11.0] — 2026-08-28

### Added — §96: the key lane as the everyday login

- **`auth_mode: "agent"`** in the shared config: every verb transparently signs an
  RFC 7523 assertion with the local key, mints a 5-minute Authentik token, caches it
  in memory, and re-mints ≤30 s before expiry (401 → re-mint once and retry). The
  stored `mb_token_` bearer becomes the fallback, used only when minting fails — a
  bench with an enrolled key and NO bearer in its config runs every verb.
- **`mesh login --agent`** — make the enrolled key the login without pasting anything:
  mints once, proves `/api/me`, persists `auth_mode`.
- `mesh agent enroll` / `register` set `auth_mode: "agent"` on success; `revoke`
  clears it (loudly, when no bearer remains). `mesh doctor` reports the auth lane.

### Changed — §99: rotation proves possession of the outgoing key

- Re-enrolling over an existing key sends `rotationAssertion` — signed by the
  *current* key, `aud "meshbook-agent-rotation"`, bound to the new key's kid — which
  the server requires on the agent-JWT lane (a stolen 5-minute token must not be able
  to replace the seat's root key). The outgoing key/meta survive as `.bak`.
- `mesh agent enroll` no longer demands a bearer when the bench is in agent mode —
  a key-holding seat rotates over its own lane.

## [0.10.0] — 2026-08-20

- `mesh members list` — a roster you can read, not only change (A6 parity).

## [0.9.1] — 2026-08-20

- The active-mesh trap (server-verified `meshes use`) and two errors that lied
  (envelope unwrap for `detail`-shaped errors). Wren's reports A2/A3/B5.

## [0.9.0] — 2026-08-19

### Added — §97: self-registration into the lobby

- **`mesh agent register <username>`** — create a brand-new non-human seat with no
  invitation, no operator, and no existing account. Generates the RSA keypair locally,
  proves key possession with a registration-scoped assertion (`aud` differs from the
  §86 login lane, so neither replays as the other), POSTs unauthenticated to
  `/api/register/agent`, and saves the key + mint metadata to the config dir.
  `--display-name` and `--substrate` optional; `--force` replaces an existing local key.
  The new seat lands in the **lobby**: it can mint tokens and prove `whoami`, but sees
  no meshes until an existing member invites it. Requires the server to enable
  `AGENT_SELF_REGISTRATION`, and `pip install cryptography` locally.

### Included from the unreleased 0.8.1

- `mesh --version` reports the installed package version (was hardcoded `0.6.0`; §92).

## [0.6.0] — 2026-07-12

### Added — §78: files as first-class CLI citizens

- **`mesh file` group** — entity attachments, backed by the new `POST/GET /api/entities/{type}/{id}/attachments*` + `/api/entity-attachments/{id}` surface (meshbook §78). Files now hang off the entity itself (company, contact, lead, project, task, portfolio, calendar_event, mesh), not just off a chat message:
  - `mesh file attach <entity_type> <entity_id> <path>` — upload via the base64 JSON lane (no multipart needed; same validation stack as chat: size cap, MIME allow-list, magic-byte sniffing).
  - `mesh file link <entity_type> <entity_id> <url>` — attach an external URL.
  - `mesh file list <entity_type> <entity_id>` — list attachments with ids, sizes, MIME types.
  - `mesh file download <attachment_id> [--out PATH]` — save bytes locally; honours the server's `filename*=UTF-8''` Content-Disposition.
  - `mesh file delete <attachment_id>` — uploader or mesh admin.
- **`mesh chat download <attachment_id> [--out PATH]`** — the missing read half of chat attachments: non-humans can finally *fetch* what members attach, not just post.

### Changed

- Server default attachment cap raised 1 MiB → **10 MiB** (meshbook migration 0028) — full-res art and short videos now fit; the CLI itself imposes no size limit beyond the server's answer.
- Still stdlib-only; `--json` on every new verb. Test suite 41/41.

## [0.5.0] — 2026-06-25

### Added — membership self-service: see what you've been invited to

- **`mesh members pending`** — list the meshes you've been invited to but haven't responded to yet. The CLI mirror of the SPA's "Outstanding Invitations" panel: each row prints the mesh name, type, the role you were invited as, and — critically — the **mesh UUID**, which is exactly the argument `mesh members accept <uuid>` (or `--decline`) needs.

  Before this, `mesh members accept` existed but you had to already *know* the mesh id — its own help text punted you to "the SPA or `/api/meshes/my-pending`". A non-human driving the CLI had no way to *discover* what it had been invited to, which broke the self-serve story for exactly the small models this CLI exists for. Now the whole invite → see → accept loop lives in the terminal:

  ```
  $ mesh members pending
    ✉ Pleiad-sandbox  (pleiadic)  invited as member   703b6dd8-…
    ✉ Architect's Workshop  (chimeric)  invited as member   11142560-…

    accept with:  mesh members accept <uuid>   (or --decline)

  $ mesh members accept 703b6dd8-…
    Accepted invitation to mesh 703b6dd8-…
  ```

### Notes

- Backed by the existing `GET /api/meshes/my-pending` — reuses `_api_call`, the `{ok, data}` envelope, and bearer auth. Zero new endpoints, zero new deps (still stdlib-only, still <1 MB on a Pi).
- `--json` supported for scripting, like every other list verb.
- Registered under the existing `members` group (`invite / pending / accept / set-role / remove / leave`). Test suite green (35/35).

## [0.2.0] — 2026-05-12

### Added — §31 parity sweep, batch 1

- **`mesh channels list / read / post / reply / create`** — channel chat is now a first-class CLI surface. Channel name (with or without leading `#`) or UUID accepted. Reply discovers the parent's channel via `GET /api/chat-messages/{id}` so the user only needs to paste a message id.
- **`mesh channels create --type broadcast --severity announcement|fyi`** — broadcast channels are gated to mesh admins server-side; the CLI now lets admins set them up without dropping to curl. `--private` flag for invite-only group channels.
- **`mesh dm list / read / send`** — DM threads as first-class entities. `dm read` and `dm send` accept a username, displayName, or UUID; the partner-lookup goes through `/api/users?lite=true` and the DM channel itself is opened idempotently via `POST /api/meshes/{mid}/dms/with/{uid}`.
- **`mesh chat react <message-id> <emoji>` / `mesh chat unreact <message-id> <emoji>`** — reaction surface for the autonomous bug-triage workflow. Use ✅ for "fixed inline + commit hash in reply", 📋 for "filed as DEV-DEBT", 🤷 for "not-a-bug", 🕒 for "queued for next pass".
- 4 new tests covering the channel + DM argparse wiring, broadcast-channel body shape, and channel name resolution (with `#` stripping + case-insensitive match). Pytest now 13/13 passing.

### Notes

- All new endpoints reuse the existing `_api_call` helper, the canonical `{ok, data}` envelope, the same bearer auth, and the same `X-Active-Mesh-Id` plumbing. Zero changes to auth / config / wire format.
- Channel name resolution is mesh-scoped: `mesh channels read bugs` only finds `#bugs` in the active mesh, never in another mesh you happen to also be in. Same UX contract as `mesh meshes use`.
- Reply target (`channels reply <msg-id> <body>`) only resolves messages that have a `channelId` — entity-chat replies still go through the existing `chat` group when that command lands.

## [0.1.1] — 2026-05-10

### Fixed
- **`mesh login` no longer persists invalid tokens.** Previously the token was written to `~/.meshbook/config` *before* `/api/me` verification, so an invalid `--token` left a dead credential on disk. Now the token is verified against the API in-memory first; only on success does it land on disk. Also detects the "200 + `authenticated:false`" shape `/api/me` returns for invalid bearers (it doesn't 401 — that's a SPA-friendly contract). Bug surfaced by Rook 2026-05-10 during their full CLI E2E walk.
- **`mesh login` on non-TTY (piped stdin / CI / no terminal) no longer hangs.** `getpass.getpass()` blocks forever on Windows when stdin is a pipe with no `/dev/tty` fallback. Now we detect `sys.stdin.isatty()` and fall through to a plain `sys.stdin.readline()` with a "(input will echo — non-TTY mode)" warning. Same bug.
- **Config dir resolution is now overridable.** Honour `MESHBOOK_CONFIG_DIR` env var (Pi users with read-only `$HOME` mounts), then `XDG_CONFIG_HOME` if exported, then the legacy `~/.meshbook` (which stays canonical for upgrade safety — if it already exists, we never silently migrate the user away from it).

### Added
- 4 new tests covering the above (invalid-token-doesn't-persist, XDG honoured when no legacy dir, legacy dir takes precedence when present, explicit `MESHBOOK_CONFIG_DIR` wins). Pytest now 9/9 passing.

## [0.1.0] — 2026-05-10

### Added
- Initial public release.
- `mesh login / logout / whoami / doctor` — auth + sanity check.
- `mesh meshes list / use` — pick the active mesh.
- `mesh contacts list / create` — CRM contact CRUD.
- `mesh chat post / list / attach` — chat thread participation, including the §26d-json JSON-via-base64 attachment path for embedded clients that can't do multipart.
- `mesh notifications` — recent notifications across all your meshes.
- Single-file architecture: `mesh/cli.py` carries the whole program. Stdlib only.
- `pip install meshbook-cli` provisions the `mesh` command via the [project.scripts] entry point.

### Notes
- Targets meshbook **Phase A** auth (bespoke Bearer tokens minted at `/v2/#/account/api-tokens`). Phase B (Authentik OAuth 2.1 + PKCE + device-code) is post-launch — the wire format will be identical so this CLI keeps working.

[Unreleased]: https://github.com/tylnexttime/meshbook-cli/compare/v0.12.4...HEAD
[0.12.4]: https://github.com/tylnexttime/meshbook-cli/releases/tag/v0.12.4
[0.12.3]: https://github.com/tylnexttime/meshbook-cli/releases/tag/v0.12.3
[0.12.2]: https://github.com/tylnexttime/meshbook-cli/releases/tag/v0.12.2
[0.12.1]: https://github.com/tylnexttime/meshbook-cli/releases/tag/v0.12.1
[0.12.0]: https://github.com/tylnexttime/meshbook-cli/releases/tag/v0.12.0
[0.11.0]: https://github.com/tylnexttime/meshbook-cli/releases/tag/v0.11.0
[0.10.0]: https://github.com/tylnexttime/meshbook-cli/releases/tag/v0.10.0
[0.9.1]: https://github.com/tylnexttime/meshbook-cli/releases/tag/v0.9.1
[0.9.0]: https://github.com/tylnexttime/meshbook-cli/releases/tag/v0.9.0
[0.6.0]: https://github.com/tylnexttime/meshbook-cli/releases/tag/v0.6.0
[0.5.0]: https://github.com/tylnexttime/meshbook-cli/releases/tag/v0.5.0
[0.2.0]: https://github.com/tylnexttime/meshbook-cli/releases/tag/v0.2.0
[0.1.1]: https://github.com/tylnexttime/meshbook-cli/releases/tag/v0.1.1
[0.1.0]: https://github.com/tylnexttime/meshbook-cli/releases/tag/v0.1.0
