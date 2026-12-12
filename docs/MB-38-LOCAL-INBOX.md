# MB-38 Local inbox: another program on this PC can queue a request for Muse

Status: PLAN, 2026-11-16. Written by Claude for the implementation agent to build (project rule: Claude decides and plans,
The implementation agent builds from a document kept in the repo). ASCII only. Branch `claude/mb-38-local-inbox`, cut from
`codex/parallel-chats` at 3ecb538. The main working folder held uncommitted MB-37 work when this was
written, so this branch must be merged by whoever owns that work AFTER it is committed; see section 9.

## 1. Why

A local program on the owner's PC is being automated "software and local models first, the Muse agent for the
harder work". When a local step cannot finish, the program needs to hand the Muse agent a narrow question, with
the image, without the owner typing it. MuseBridge already has everything except the door:

- `Core.send(text, conversation_id=..., image=...)` starts a turn from the PC.
- `RequestQueue` (`musebridge/request_queue.py`) is a durable per-conversation queue with images, an
  idempotency key (`automatic_request`, unique index), a 100-pending cap, and holds after restart, Stop
  Work, disconnect, archive or an uncertain send.
- `Worker.drive_conversation` (`musebridge/app.py`) delivers queued requests in order when the chat is
  ready, and never replays an uncertain one.

What is missing: any way for a process other than MuseBridge itself to call `queue.add`. Today the only
message accepted from outside is the activation listener's exact `show\n` (`musebridge/activation.py`).

The owner's words (2026-11-16): the capability "hasn't ... been implemented ... It would be a good feature".

## 2. What this is, in one paragraph

An OPT-IN, per-conversation "local inbox". The owner turns it on for one dedicated project conversation
and gets a secret. A local program holding that secret can connect to a current-user named pipe and ask
MuseBridge to add one request (text, optional image, an idempotency key) to THAT conversation's existing
queue. From there nothing is new: the request waits its turn, is delivered by the existing driver, obeys
every existing hold, and is visible, editable and cancellable in the existing Queue view. The inbox can
also be asked about a request it accepted (its queue state). It cannot read replies, cannot choose a
different conversation, cannot change settings, cannot resume a held queue, and cannot run tools.

## 3. Decisions (each is settled; do not reopen while building)

D1. Opt-in and off by default. No inbox exists until the owner creates one in the UI. No listener is
    opened while no inbox is enabled. README's "no public listener" stays true: this is a current-user
    local pipe, like the activation listener, and the docs must say so in those words.

D2. One inbox = one dedicated conversation. Never Main (`cid == 'main'` is refused by `RequestQueue.add`
    already; refuse earlier with a clear error). An archived conversation's inbox refuses requests. At
    most 4 inboxes in total.

D3. The secret. 32 random bytes, shown once to the owner as url-safe base64 with the prefix `mbi_`,
    copied by an explicit button. MuseBridge stores only its SHA-256 (in the catalog) and compares with
    `hmac.compare_digest`. Regenerate replaces it; Delete removes the inbox. A wrong or missing secret
    gets the same generic refusal as an unknown inbox and is counted (see D8).
    Why a secret when every same-user process is already trusted with the user's files: the pipe is a
    way to make a tool-using agent act. A process that merely runs as the user should not get that by
    guessing a pipe name. The secret makes the grant explicit and revocable. It is NOT a sandbox and the
    docs must not call it one.

D4. Nothing bypasses the queue's holds. An inbox request is added as an ordinary pending row (NOT an
    `automatic_run` continuation). After a restart every queue is held, exactly as today, and the owner
    presses Queue -> Resume pending. That means unattended delivery stops at a restart until the owner
    resumes. This is deliberate for the first version. A per-inbox "resume delivery by itself after
    restart" switch is recorded as follow-up F1 and must not be built now.
    Consequence to implement carefully: `RequestQueue.add` currently does
    `if not automatic_run: self.held.discard(cid)` and then enables the conversation if it is not held.
    That is right for a request the OWNER queues by hand (his action is the resume). It is WRONG for an
    inbox request: an outside program must never be able to lift a hold. Add a keyword
    `resume=True` to `add`; the inbox passes `resume=False`, which skips BOTH the `held.discard` and the
    `enabled.add`. Existing callers keep today's behaviour unchanged. Test both.

D5. Idempotency. The client must send `key`: 1 to 128 chars of `[A-Za-z0-9._:-]`. MuseBridge stores
    `automatic_request = 'inbox:' + inbox_id + ':' + key`. The same key again returns the SAME request id
    and `duplicate: true`, whatever its state, and adds nothing, even if text or image differ (first
    write wins; the client is told). Keys never expire in v1.

D6. Marking. The text delivered to Muse is prefixed by MuseBridge, not by the client, with one line:
    `[Local inbox: <inbox name>] ` followed by a newline and then the client's text. The inbox name is
    set by the owner (1 to 40 chars, letters, digits, space, `-`, `_`). The client cannot alter or forge
    this line: strip any leading line of the client's text that starts with `[Local inbox:`. The Queue
    view shows the same prefix, so the owner can tell at a glance what came from outside. The total
    after prefixing must still fit the queue's 65536-byte limit; the client limit is therefore 60000
    bytes of UTF-8.

D7. Images. At most one image per request (the queue row holds one). The client sends base64 and a MIME
    type; MuseBridge builds it with `musebridge.media.from_bytes`, which validates and never resizes.
    Reject anything it rejects, with its safe public message. Decoded size limit is the SDK's
    `MAX_IMAGE_BYTES`. No file paths are accepted from the client in v1: bytes only. (A path would let
    an outside program make MuseBridge read arbitrary files.)

D8. Bounds, as named constants in the new module:
    - frame: one request per connection, one newline-terminated JSON object, at most
      `MAX_IMAGE_BYTES * 4 // 3 + 70000` bytes; connection closed after the reply;
    - time: 5 seconds to send the whole frame, else closed with no reply;
    - concurrent connections: 4; more are closed at once;
    - accepted requests: at most 30 per inbox per rolling hour, and the queue's own 100 pending;
    - failed secrets: after 10 failures in 10 minutes for an inbox name, or 30 overall, the listener
      refuses everything for 10 minutes and says so in Activity once.
    Every limit has a test.

D9. Replies. v1 does not return Muse's answer. `status` returns the request's queue state only
    (`pending`, `sending`, `acknowledged`, `unknown`, `cancelled`) and, when acknowledged, nothing more.
    Reason: Main's stream cannot attribute replies to requests, and reply text would turn the inbox into
    a way to read conversations. Programs that need an answer give Muse a tool to call (the sending
    program can expose a local MCP server and the owner grants its tools in MuseBridge, per the existing MCP rules).
    Returning reply text is follow-up F2.

D10. Threading. The pipe server lives on the Qt GUI thread, like `install_activation`. `RequestQueue.add`
    takes `catalog.lock` and is already called from the GUI thread for Ctrl+Shift+Enter; call it the same
    way. Do not touch the asyncio loop from the listener. Keep every handler non-blocking: decode and
    validate, call `add`, reply, close. Image validation of a large image may take tens of
    milliseconds; that is acceptable on the GUI thread at these limits, but measure it in a test with a
    maximum-size image and record the number in the evidence file.

D11. The client is stdlib only. On Windows a `QLocalServer` named `X` is the named pipe `\\.\pipe\X`.
    Ship `musebridge/inbox_client.py` with no PySide6 and no musebridge imports beyond itself, so another
    project can copy the one file: `submit(pipe_name, secret, key, text, image_bytes=None,
    image_mime=None, timeout=5.0, *, inbox)` and `status(pipe_name, secret, request_id, timeout=5.0,
    *, inbox)` (the shared pipe needs the inbox name; corrected after review), each
    returning the decoded reply dict or raising `InboxUnavailable` when MuseBridge is not running or the
    pipe is busy (after bounded retries on `ERROR_PIPE_BUSY`, total at most the timeout). Also runnable:
    `python -m musebridge.inbox_client submit --pipe ... --key ... --text-file ... [--image ...]` reading
    the secret ONLY from the environment variable `MUSEBRIDGE_INBOX_SECRET` (never a command-line
    argument, which other processes can read).

D12. Pipe name. `MuseBridge-inbox-` + the same profile digest `activation._server_name` uses. One pipe
    for all inboxes; the request names its inbox. The UI shows the full pipe name with a copy button.
    Use `QLocalServer.SocketOption.UserAccessOption`, as activation does.

## 4. Wire format (JSON, UTF-8, one line each way)

Request:

    {"v": 1, "op": "submit", "inbox": "<inbox name>", "secret": "mbi_...", "key": "<idempotency key>",
     "text": "<request text>", "image": {"mime": "image/jpeg", "base64": "..."}}

    {"v": 1, "op": "status", "inbox": "<inbox name>", "secret": "mbi_...", "id": "<request id>"}

`image` is optional. Unknown top-level fields are refused (strictness is a feature: it stops a client
believing an option was honoured).

Reply, always one object then close:

    {"ok": true, "id": "<request id>", "state": "pending", "duplicate": false, "delivery": "enabled"}
    {"ok": true, "id": "<request id>", "state": "acknowledged"}
    {"ok": false, "error": "<code>", "message": "<one plain sentence>"}

`delivery` is `enabled` or `held` (the conversation's queue is held: the request is stored and will go
when the owner resumes). Error codes, exhaustive: `bad_request`, `refused` (unknown inbox, wrong secret,
disabled inbox: indistinguishable on purpose), `archived`, `too_large`, `bad_image`, `queue_full`,
`rate_limited`, `locked_out`, `not_found` (status for an id this inbox did not create), `internal`.
`message` never contains the secret, the request text, a path, or an exception repr.

`status` only answers for request ids whose `automatic_request` starts with this inbox's prefix.

## 5. Storage

Catalog schema goes 5 -> 6 in `musebridge/execution.py`, in the existing migration style:

    CREATE TABLE IF NOT EXISTS local_inboxes_v1(
        id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, conversation_id TEXT NOT NULL UNIQUE,
        secret_sha256 TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
        created REAL NOT NULL, updated REAL NOT NULL)
    CREATE TABLE IF NOT EXISTS local_inbox_log_v1(
        id INTEGER PRIMARY KEY AUTOINCREMENT, inbox_id TEXT, at REAL NOT NULL,
        outcome TEXT NOT NULL, queue_id TEXT)

The log keeps outcome codes and ids only (never text, key, or secret) and is trimmed to the newest 2000
rows. The rate limit in D8 is computed from it, so it survives a restart. Check what else reads
`PRAGMA user_version` (tests, the context header, `MASTERPLAN.md` says "catalog schema 5") and update
each. An existing schema-5 catalog must open and gain the tables with no data change; test with a
schema-5 fixture built in the test.

## 6. Code

New `musebridge/local_inbox.py`:
- `InboxRegistry(catalog)`: create / list / regenerate / set_enabled / delete / verify(name, secret) ->
  inbox row or None; rate and lockout accounting; `log`.
- `handle(registry, queue, catalog, frame_bytes) -> dict`: PURE of Qt. All validation and the call to
  `queue.add(cid, text, image, automatic_request=..., resume=False)`. This is where almost every test
  aims; it must be callable with fakes and no event loop.
- `install_local_inbox(parent, directory, registry, queue, catalog, activity)`: the `QLocalServer`,
  bounded reads and timeouts modelled on `install_activation` (same care about slow clients, aborted
  sockets and deleteLater ordering), calling `handle`. Returns the server or None when no inbox is
  enabled; `refresh()` starts or stops listening when inboxes change.

New `musebridge/inbox_client.py` (D11).

`musebridge/request_queue.py`: the `resume` keyword (D4). Nothing else.

`musebridge/app.py`: construct the registry beside the queue in `Worker.__init__`; install the listener
in `main()` next to `install_activation`; close it in `closeEvent` / `Worker.close` before the queue is
torn down. Keep this diff as small as possible: the main working folder has uncommitted edits to this
file (section 9).

UI (`musebridge/queue_ui.py` and a small dialog): in the Queue view of a dedicated conversation, a
"Local inbox..." button opens a dialog: state in words, name field, Create, Copy pipe name, Copy secret
(only at creation or regeneration; afterwards the dialog says the secret cannot be shown again),
Regenerate secret, Disable / Enable, Delete, and the last 20 log lines (time, outcome). In Main the
button is disabled with the tooltip "Local inbox needs a dedicated conversation". Queue rows that came
from an inbox show the D6 prefix (they already will, since it is part of the text). Overview should count
inbox-held requests like any other held queue; verify rather than assume.

Do not add a tool for Muse. Muse must not be able to create, enable or read an inbox (same rule as MCP
grants and hooks: "Muse cannot enable servers or grant access").

## 7. Tests (pytest, in the existing style; no network, no real Muse)

`tests/test_local_inbox.py` against `handle` with a real `Catalog` in a temp directory and the real
`RequestQueue`:
1. submit adds exactly one pending row to the bound conversation, with the D6 prefix; a forged prefix
   line in the client text is stripped.
2. same key twice: one row, second reply `duplicate: true` with the same id, even with different text.
3. wrong secret, unknown inbox, disabled inbox: byte-identical replies; nothing added; failures counted;
   lockout after the D8 thresholds and recovery after the window (inject the clock).
4. Main and archived conversations refused; an inbox cannot be created for Main.
5. HELD QUEUE STAYS HELD: construct the queue the way a restart does (all conversations held), submit,
   assert the row is pending, the conversation is still in `queue.held`, not in `queue.enabled`, and
   `claim(cid)` returns None. Then `queue.resume(cid)` and `claim` returns it. This is the most
   important test in the file.
6. owner-queued requests still lift the hold as before (regression for the `resume` default).
7. every limit in D8 (frame size, text size, image size, rate per hour from the log across a simulated
   restart, 100 pending -> `queue_full`).
8. images: valid JPEG and PNG accepted and stored byte-identical; wrong MIME, truncated data, oversized,
   and non-base64 give `bad_image` with the safe message; no path field is honoured.
9. unknown fields, wrong `v`, missing `key`, bad key characters -> `bad_request`.
10. `status`: own request by id in each state; another inbox's id and a hand-queued id -> `not_found`.
11. no reply or log row ever contains the secret or the request text (assert over the whole log table
    and every reply in the test run).
12. schema 5 -> 6 migration on a schema-5 fixture.

`tests/test_local_inbox_pipe.py` (Qt, offscreen, like `tests/test_activation.py`): a real round trip
through the pipe using `inbox_client.submit` from a second thread; a slow client is dropped at 5 s with
no reply and no row; an oversized frame is dropped; a fifth concurrent connection is refused; no listener
exists while no inbox is enabled, one appears after `refresh()` when an inbox is created, and it is gone
after the last inbox is deleted; `InboxUnavailable` when nothing is listening.

`tests/test_inbox_client.py`: the client imports with PySide6 blocked (`sys.modules['PySide6'] = None`);
the CLI refuses a `--secret` argument and reads the environment variable.

Run before reporting: `.venv\Scripts\python.exe -m pytest -q tests\test_local_inbox.py
tests\test_local_inbox_pipe.py tests\test_inbox_client.py tests\test_request_queue.py
tests\test_activation.py tests\test_execution.py tests\test_finish_line.py`. The orchestrator runs the
full suite afterwards.

## 8. Documents to update in the same change (ASCII only)

- `RUNNING.md`: a "Local inbox" paragraph under "Harness features": what it is, that it is off until
  created, current-user pipe not a network listener, the secret is shown once, holds still apply after a
  restart, how to delete it. Correct the sentence "No telemetry or public listener is implemented" only
  if needed to stay exactly true.
- `README.md` feature list: one line.
- `HARNESS-UPGRADE-PLAN.md`: an "MB-38 Local inbox" item after MB-37 pointing at this file, and a
  Progress checkbox. `MASTERPLAN.md`: one row in the current-upgrade table and "catalog schema 6".
  These two files have uncommitted edits in the main working folder: make the smallest possible
  additions so the later merge is trivial.
- `evidence/MB-38-local-inbox.md`: what was built, test counts, the measured GUI-thread time for a
  maximum-size image, and what was NOT verified (a real Muse turn started through the inbox; that needs
  the owner's connected app).
- `docs/muse-skill`: no change. Muse is not told about the inbox; it just receives marked requests.

## 9. Merge note (read before touching the main working folder)

On 2026-11-16 `Documents\MuseBridge` (branch `codex/parallel-chats`) held uncommitted MB-37 work: 21
modified files including `musebridge/app.py`, `README.md`, `RUNNING.md`, `MASTERPLAN.md`,
`HARNESS-UPGRADE-PLAN.md`, and new untracked modules (`companion.py`, `main_chat.py`, `chat_view.py`,
others). This branch was cut from the last commit and does NOT contain that work. Do not build or test
MB-38 in the main folder, do not stash or reset there, and do not merge this branch until MB-37 is
committed. After that: merge, re-run the full suite, and check by hand that the companion's compact Main
composer still cannot reach the inbox (it must not: Main has no queue).

## 10. Follow-ups, not in this item

F1. Per-inbox owner switch "resume delivery by itself after restart", with its own safety review.
F2. Returning Muse's reply text for an inbox request, for dedicated conversations only.
F3. More than one image per request.
F4. A sender-side MCP server so Muse can hand answers back (separate follow-up design, not in this repo).

## 11. Done when

- All tests in section 7 pass and the full suite passes on this branch.
- With no inbox created, behaviour and listeners are identical to before (assert in a test).
- A held queue cannot be un-held by anything arriving through the pipe.
- The evidence file exists and states plainly what was not verified live.

## 12. Review round 1 (Terra 6.1, 2026-11-16) and the fixes it requires

The first build passed its 118 tests. An independent read-only review then found the defects below.
R1 to R5 must be fixed before this branch can be merged. Each fix needs a test that fails without it.

R1. (serious) A request from the inbox could be delivered without the owner resuming. A conversation
    created AFTER `RequestQueue` starts is in neither `held` nor `enabled`. An inbox request there is
    stored as pending and reported `delivery: held`. Later `finish_line.queue_after_run` calls
    `queue.add(..., automatic_run=...)`; because the id is not in `held`, `add` puts it in `enabled`,
    and the driver then sends the earlier inbox row. Decision: an inbox admission into a queue that is
    not currently enabled must leave that queue explicitly HELD. In `add`, when `resume` is false and
    `cid not in self.enabled`, call the equivalent of `hold(cid)` (add to `held`). Then no automatic
    add can enable it; only the owner's Resume or his own hand-queued request can. A queue the owner
    already enabled stays enabled and the inbox request is delivered in order, which is the intended
    unattended path. The cost, accepted: finish-line prompts in such a conversation also wait for
    Resume. Tests: (a) conversation created after the queue object, inbox submit, then a finish-line
    style `add(cid, text, automatic_run='r1', automatic_request='f1')`: `claim(cid)` is None and
    `cid in queue.held`; (b) the same through `Worker.drive_conversation` with a fake core, asserting
    `core.send` is never awaited; (c) already-enabled queue: inbox request is claimed in order.

R2. (serious) `held` and `enabled` are plain sets changed from the GUI thread and the worker thread,
    and `claim` checks only `enabled`. Give `RequestQueue` one `threading.RLock` taken by `add` (around
    the set changes), `resume`, `hold`, and `claim`; and make `claim` return None when `cid in
    self.held` even if it is also in `enabled`. Test: with the id forced into both sets, `claim`
    returns None; a threaded stress test of hold-versus-automatic-add never ends with a claim after a
    hold was requested.

R3. After a conversation is archived, a retry of an accepted key and a `status` call both returned
    `archived`, so a client that lost a reply could not learn its request id (breaks D5). Order in
    `_handle` becomes: authenticate; `status` and duplicate-key lookup answer normally whatever the
    archived state; only a NEW admission is refused with `archived`. Tests for both.

R4. The inbox could fill the last of the 100 pending slots; the finish-line prompt's `add` then raises
    and the worker holds the whole queue. The inbox refuses with `queue_full` at 90 pending
    (`INBOX_PENDING_LIMIT = 90`), leaving room for the owner's and the finish-line's own requests.
    Test at 89 and 90.

R5. The lockout existed only in memory, so restarting MuseBridge cleared it. Persist the lockout
    deadline (one row in a small table, or a column: your choice, in the migration to schema 6) and
    read it at start. Failure counters may stay in memory. Test across a simulated restart.

R6. Listener hardening: every slot body (`collect`, `disconnected`, timeout, write-and-close) wrapped
    so that any exception ends in ONE idempotent cleanup that removes the client from the connection
    set; a test that raises inside the handler and inside a write and asserts the set returns to
    empty and a fifth-then-first connection still works afterwards.

R7. Client deadline: after a timed-out overlapped operation, do not wait without bound for the
    cancellation to complete. Bound that wait by the remaining deadline plus a small fixed grace, and
    if it is exceeded abandon the handle (close it) and raise `InboxUnavailable`. Keep buffers alive
    until the handle is closed.

R8. Refusal timing: do the same catalog lookup and the same log write for every refused name,
    including malformed and over-long ones (truncate the name to 40 characters for accounting, never
    store it). Do not claim constant time anywhere in docs or comments; say "the reply does not say
    which".

R9. The dialog's one-second refresh erased its own error text. An error stays until the next user
    action or a successful retry.

R10. Rewrite `evidence/MB-38-local-inbox.md` after the fixes: leave the test counts and the
    maximum-image GUI-thread time as clearly marked placeholders for the orchestrator to fill in
    (it runs the tests; the build sandbox cannot start the interpreter), and state what stays
    unverified: a real Muse turn through the inbox, and behaviour after the MB-37 merge.

Not changing: D9 (no reply text), D4's no-auto-resume rule, the secret scheme.

Also: do NOT rewrite existing non-ASCII punctuation in files you edit (arrows, dashes, curly quotes in
`MASTERPLAN.md`, `README.md`, `RUNNING.md`, `app.py` strings). The first build did, and it was
reverted: it bloats the diff against files that have uncommitted edits elsewhere. "ASCII only" applies
to the text you ADD.
