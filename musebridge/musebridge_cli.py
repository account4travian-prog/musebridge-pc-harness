"""musebridge — ask Atlas (Muse) for work from a program on this PC.

Runs on the owner's Windows PC, next to MuseBridge. It does not talk to
Muse itself and holds no credentials: it hands one request to the *running*
MuseBridge app over that app's current-user local IPC endpoint
(musebridge/musebridge_ipc.py), MuseBridge queues and sends it through its own
guarded request queue, and this CLI reads the outcome back from the harness
database (harness.sqlite) that MuseBridge maintains.

Installed on PATH as `musebridge` (a musebridge.cmd shim next to codex.cmd /
claude.cmd in %APPDATA%\\npm), callable from any working directory — the
way a local agent program (e.g. a Claude Code / Opus session) calls the
Codex CLI for GPT models:

    musebridge exec "run the relay claim tests and fix what fails"
    musebridge --help

`exec` is the Codex-style form: it waits for Atlas to finish and prints
ONLY the reply text to stdout (progress and errors go to stderr), so a
calling program can consume the reply directly. `call` is the explicit
form with a JSON acknowledgement, for callers that want the queue_id
first and poll themselves:

    musebridge call "task text" --wait
    musebridge status <queue_id>
    musebridge result <queue_id>
    musebridge conversations

The dedicated conversation is configured once, at install time — callers
do not pass it per call:

    musebridge config set-default --conversation <dedicated-conversation-id>
    musebridge config show

Resolution order for the conversation: --conversation flag, then the
MUSEBRIDGE_CONVERSATION_ID environment variable, then the configured default
(musebridge-cli.json in the MuseBridge data directory). 'main' is never a
valid target and is refused by the protocol layer.

Exit codes: 0 = reply finished (or info printed), 1 = local fatal error
or the stdout pipe was closed by the reader (nothing was refused and
nothing was sent anywhere by this failure), 2 = timed out while
waiting (the request may still complete; check `status`, never resend
blindly), 3 = the queue reports an unknown/held outcome — inspect in
MuseBridge before doing anything else, 4 = request refused or MuseBridge
not reachable, 5 = bad arguments / unknown conversation or queue id,
6 = transport drop during admission (the connection to MuseBridge broke
before the request was confirmed admitted; retry the exact same command
with the same --request-id), 7 = run finished but produced no reply text
(error_kind "empty_reply"; the task did run — check the conversation and
the project files before deciding, and do not blindly resend).

Every call carries a caller-generated request_id. MuseBridge deduplicates
on it, so retrying the exact same `call` command after a dropped connection
returns the original queue_id instead of sending the task twice. Re-running
the same command with the same --request-id is also the queue_id lookup:
the deduplicated response hands back the original queue_id.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import sqlite3
import sys
import time
import uuid
from pathlib import Path

from .musebridge_protocol import server_name

DONE_RUN_STATES = {"remote_finished", "remote_reply_finished"}
FAILED_RUN_STATES = {"interrupted"}

# Wave 2 (Bug 9): a run that finishes with an empty reply gets a short
# grace window of re-polling before the CLI concludes the reply is
# really absent — the reply row can land slightly after the run state.
# Module-level so tests can shrink it.
EMPTY_REPLY_GRACE_S = 10.0
EMPTY_POLL_INTERVAL_S = 1.0

# visual_feedback_v1 states in which a screenshot continuation is still
# in flight (vision.py: capturing -> pending -> sending -> acknowledged /
# unknown / cancelled; held/failed are terminal for waiting purposes).
CONTINUATION_ACTIVE_STATES = {"capturing", "pending", "sending"}
# Run states after which a continuation delivery run can produce no
# further reply of its own (its own continuations are followed via the
# chain walk, not via this set).
CONTINUATION_TERMINAL_RUN_STATES = DONE_RUN_STATES | {
    "interrupted", "unknown", "failed", "succeeded"}

# jobs.sqlite3 states after which a job is finished for good (jobs.py).
JOB_TERMINAL_STATES = {"succeeded", "failed", "cancelled", "interrupted",
                       "outcome_unknown"}

USAGE_RULES = """\
Rules for calling programs:
- musebridge exec "task" waits and prints only Atlas's reply to stdout.
- A call is all Atlas gets: make the task self-contained — name the
  project/work item, the exact deliverable, and how to verify it. For
  long work, tell Atlas to write the deliverable to a file and reply
  with the file path plus a summary; only the reply text comes back.
- Exit 1 (local fatal / output pipe closed): the failure is on this
  machine, in this CLI — nothing was refused. Check the local error.
- Exit 2 (timeout): the request may still complete. Poll with
  `musebridge status <queue_id>` / `musebridge result <queue_id>`. NEVER resend.
- Exit 3 (held/unknown): stop and inspect in MuseBridge first.
- Exit 4 (refused/unreachable): MuseBridge is not running or the
  request was refused. Report it; do not fall back to another
  conversation, and never target the 'main' conversation.
- Exit 5 (bad arguments / unknown id): fix the arguments; there is
  nothing to poll.
- Exit 6 (transport drop): the connection to MuseBridge dropped during
  admission. Retry the exact same command with the same --request-id;
  the queue deduplicates on it, and the retry returns the original
  queue_id if the request had in fact been admitted.
- Exit 7 (finished, no reply): the run finished but produced no reply
  text. The task did run — check the conversation and the project
  files before deciding; do not blindly resend.
- musebridge resume <queue_id> resumes a held/interrupted request as a NEW
  request (new --request-id, never a replay) that carries the old
  run's reason, partial reply, changed files and live jobs, and tells
  Atlas to re-check the worktree state before continuing.
- Retrying the same call after a dropped connection: reuse the same
  --request-id; the queue deduplicates on it.
"""


# ---------------------------------------------------------------- stdio

def _force_utf8_stdio() -> None:
    """Force stdout/stderr to UTF-8 before anything is printed.

    On Windows, piped stdout defaults to the locale code page (cp1252),
    so printing a reply containing characters outside cp1252 (arrows,
    check marks, CJK, emoji) raises UnicodeEncodeError, and cp1252 bytes
    for characters that do exist there (e.g. the em dash) are invalid
    UTF-8 for the calling program reading the pipe. Reconfiguring both
    streams to UTF-8 (with replacement on encode errors) makes every
    print in this CLI — replies, --help text, JSON — safe. Streams that
    cannot be reconfigured (e.g. io.StringIO substituted by tests) are
    left as-is.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def print_reply(reply) -> None:
    """Print a reply text (the `exec` / `result` deliverable) and flush,
    so a pipe reader sees it immediately and a broken pipe surfaces here,
    inside main()'s BrokenPipeError handler, not at interpreter shutdown."""
    print(reply or "", flush=True)


class _ArgumentParser(argparse.ArgumentParser):
    """ArgumentParser whose syntax errors exit 5 (the documented
    bad-arguments code) instead of argparse's default 2, which this CLI
    documents as 'timed out while waiting'. --help still exits 0."""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(5, f"{self.prog}: error: {message}\n")



# ---------------------------------------------------------------- data dir

def find_data_dir() -> Path:
    """Mirror musebridge.storage.default_directory's selection, minus DPAPI:
    the first known location that actually holds a harness database."""
    override = os.environ.get("MUSEBRIDGE_DATA_DIR")
    if override:
        return Path(override).expanduser()
    base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    candidates = [base / "MuseBridge"]
    packages = base / "Packages"
    if packages.is_dir():
        candidates.extend(sorted(packages.glob("OpenAI.Codex_*/LocalCache/Local/MuseBridge")))
    for path in candidates:
        if (path / "harness.sqlite").is_file():
            return path
    return candidates[0]


def db_path() -> Path:
    return find_data_dir() / "harness.sqlite"


# ---------------------------------------------------------------- config

def config_path() -> Path:
    return find_data_dir() / "musebridge-cli.json"


def load_config() -> dict:
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_config(config: dict) -> Path:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return path


def resolve_conversation(explicit: str | None) -> str | None:
    """--conversation flag > MUSEBRIDGE_CONVERSATION_ID env > configured
    default (musebridge-cli.json, written by `musebridge config set-default`)."""
    if explicit:
        return explicit
    env = os.environ.get("MUSEBRIDGE_CONVERSATION_ID")
    if env:
        return env
    default = load_config().get("default_conversation")
    return default if isinstance(default, str) and default else None


NO_CONVERSATION = ("no conversation selected: pass --conversation, set "
                   "MUSEBRIDGE_CONVERSATION_ID, or run "
                   "`musebridge config set-default --conversation <id>` "
                   "(find ids with `musebridge conversations`)")


# ---------------------------------------------------------------- transport

def send_request(payload: dict, *, endpoint: str | None = None,
                 timeout: float = 10.0) -> dict:
    """One request, one response, over the local IPC endpoint.

    Windows: the endpoint is a named pipe (Qt QLocalServer). Tests and
    non-Windows runs may point MUSEBRIDGE_CLI_ENDPOINT at a Unix socket path.
    """
    data = (json.dumps(payload) + "\n").encode("utf-8")
    endpoint = endpoint or os.environ.get("MUSEBRIDGE_CLI_ENDPOINT")
    if endpoint and Path(endpoint).is_socket():
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect(endpoint)
        sock.sendall(data)
        raw = _read_line(sock.recv)
        sock.close()
        return json.loads(raw.decode("utf-8"))
    if sys.platform == "win32":
        name = endpoint or server_name(find_data_dir())
        pipe = open("\\\\.\\pipe\\" + name, "r+b", buffering=0)
        try:
            pipe.write(data)
            raw = _read_line(pipe.read1 if hasattr(pipe, "read1") else pipe.read)
        finally:
            pipe.close()
        return json.loads(raw.decode("utf-8"))
    raise RuntimeError("MuseBridge IPC endpoint not found "
                       "(is MuseBridge running on this PC?)")


def _read_line(recv, limit: int = 1024 * 1024) -> bytes:
    buf = bytearray()
    while b"\n" not in buf and len(buf) <= limit:
        chunk = recv(65536)
        if not chunk:
            break
        buf.extend(chunk if isinstance(chunk, (bytes, bytearray)) else bytes(chunk))
    return bytes(buf).split(b"\n", 1)[0] + b"\n"


# ---------------------------------------------------------------- db reads

def open_db() -> sqlite3.Connection:
    path = db_path()
    if not path.is_file():
        raise RuntimeError(f"harness database not found at {path}")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def _query(conn, sql, args=()):
    for attempt in range(5):
        try:
            return [dict(r) for r in conn.execute(sql, args)]
        except sqlite3.OperationalError:
            if attempt == 4:
                raise
            time.sleep(0.2)


def queue_row(conn, conversation_id: str, queue_id: str) -> dict | None:
    rows = _query(conn, "SELECT id,conversation_id,state,created,updated,run_id "
                        "FROM request_queue_v1 WHERE id=? AND conversation_id=?",
                  (queue_id, conversation_id))
    return rows[0] if rows else None


def run_state(conn, run_id: str | None) -> str | None:
    if not run_id:
        return None
    rows = _query(conn, "SELECT state FROM runs WHERE id=?", (run_id,))
    return rows[0]["state"] if rows else None


def latest_reply(conn, conversation_id: str, since: float) -> str | None:
    rows = _query(conn, "SELECT text FROM messages WHERE conversation_id=? "
                        "AND role='Muse' AND created>=? ORDER BY created DESC LIMIT 1",
                  (conversation_id, since))
    return rows[0]["text"] if rows else None


def _table_exists(conn, name: str) -> bool:
    try:
        rows = conn.execute("SELECT name FROM sqlite_master "
                            "WHERE type='table' AND name=?", (name,))
        return rows.fetchone() is not None
    except sqlite3.Error:
        return False


def _columns(conn, table: str) -> set:
    try:
        return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return set()


def _reply_is_empty(reply) -> bool:
    return reply is None or (isinstance(reply, str) and not reply.strip())


def continuation_pending(conn, conversation_id: str, run_id) -> dict:
    """Wave 2 (Bug 9b): is a visual continuation of this run still in
    flight? A screen.look turn is designed to end with no reply text;
    the image is delivered by a NEW run (visual_feedback_v1.delivery_
    run_id), which may itself request further looks (chain_id chains,
    parent_run_id = the previous delivery run). Walk the chain: a
    feedback row in an active state, or a delivery run that has not
    reached a terminal state, means the request is NOT done — the
    eventual reply is the continuation run's reply, which lands as an
    ordinary Muse message in this conversation. Defensive: a missing
    table/columns or any DB error reads as "no continuation"."""
    info = {"pending": False, "states": [], "delivery_run_ids": []}
    if not run_id or not _table_exists(conn, "visual_feedback_v1"):
        return info
    frontier = [run_id]
    seen = set()
    for _ in range(8):  # the harness caps chains at 6 steps
        current = [r for r in frontier if r not in seen]
        if not current:
            break
        seen.update(current)
        marks = ",".join("?" * len(current))
        try:
            rows = _query(conn, "SELECT state,delivery_run_id "
                                "FROM visual_feedback_v1 "
                                "WHERE conversation_id=? "
                                f"AND parent_run_id IN ({marks})",
                          (conversation_id, *current))
        except sqlite3.Error:
            return info
        frontier = []
        for row in rows:
            state = row.get("state")
            if state:
                info["states"].append(state)
            if state in CONTINUATION_ACTIVE_STATES:
                info["pending"] = True
            delivery = row.get("delivery_run_id")
            if delivery:
                info["delivery_run_ids"].append(delivery)
                frontier.append(delivery)
                dstate = run_state(conn, delivery)
                if (dstate is not None
                        and dstate not in CONTINUATION_TERMINAL_RUN_STATES):
                    info["pending"] = True
    return info


def _parse_event(row):
    """(seq, kind, payload) for one events row; payload is the decoded
    JSON `data` dict, or None when it is not a JSON object string."""
    payload = None
    data = row.get("data")
    if isinstance(data, str):
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            payload = None
    if not isinstance(payload, dict):
        payload = None
    return row.get("seq") or 0, row.get("kind") or "", payload


def event_reason(conn, conversation_id: str, run_id):
    """Wave 4 (Bug 8): best-effort interruption reason from the events
    table. Events carry no run_id column — the linkage is inside the
    JSON `data` payload (e.g. {"run_id": ..., "reason": "workspace
    scope changed"}). Returns (reason, reason_source): a recorded
    reason wins; a run.started for a DIFFERENT run right after this
    run's run.interrupted is reported as an INFERRED supersession,
    never dressed up as recorded; otherwise (None, "none recorded").

    Scan depth (checker fix): the scan is narrowed in SQL to events
    whose payload text carries THIS run_id (payloads are verified
    after parsing, so the LIKE is only a pre-filter). A reason
    recorded for this run is therefore found no matter how many
    unrelated events were written after it — the previous
    newest-500-events scan went blind in busy conversations. The
    supersession scan pages run.started events after this run's
    run.interrupted in chunks, with the same protection."""
    if not run_id or not _table_exists(conn, "events"):
        return None, "none recorded"
    try:
        rows = _query(conn, "SELECT seq,kind,data FROM events "
                            "WHERE conversation_id=? AND data LIKE ? "
                            "ORDER BY seq DESC LIMIT 10000",
                      (conversation_id, f"%{run_id}%"))
    except sqlite3.Error:
        return None, "none recorded"
    parsed = [_parse_event(row) for row in rows]
    for _seq, _kind, payload in parsed:
        if payload is not None and payload.get("run_id") == run_id:
            reason = payload.get("reason")
            if isinstance(reason, str) and reason.strip():
                return reason, "recorded"
    interrupted_seq = None
    for seq, kind, payload in parsed:
        if (kind == "run.interrupted" and payload is not None
                and payload.get("run_id") == run_id):
            interrupted_seq = seq
            break
    if interrupted_seq is not None:
        # Page through the run.started events that follow, oldest
        # first, until a different run's start is found or the scan
        # is exhausted (chunked, with a generous overall bound that
        # counts only run.started rows, never this run's own window).
        scanned = 0
        while scanned < 20000:
            try:
                batch = _query(conn, "SELECT seq,kind,data FROM events "
                                     "WHERE conversation_id=? "
                                     "AND kind='run.started' AND seq>? "
                                     "ORDER BY seq ASC LIMIT 500 OFFSET ?",
                               (conversation_id, interrupted_seq, scanned))
            except sqlite3.Error:
                break
            if not batch:
                break
            for row in batch:
                _seq, _kind, payload = _parse_event(row)
                if (payload is not None
                        and payload.get("run_id") not in (None, run_id)):
                    return ("superseded by a newer send in the same "
                            "conversation",
                            "inferred: a run.started event for a "
                            "different run follows this run's "
                            "run.interrupted event; no reason was "
                            "recorded")
            scanned += len(batch)
            if len(batch) < 500:
                break
    return None, "none recorded"


def changed_files_for_run(conn, run_id):
    """The run's changed-files list. In staging the harness records
    every published mutation in finish_changes_v1 (finish_line.py
    `changed(cid, run_id, path)`), keyed by run_id. Returns
    (list_or_None, source): None when the table is absent/unreadable,
    with the source saying where the record actually lives."""
    if not run_id or not _table_exists(conn, "finish_changes_v1"):
        return None, ("finish_changes_v1 table not present in "
                      "harness.sqlite; per-run changes otherwise live "
                      "only in the harness shadow-git trees "
                      "(shadow_runs_v1), which this CLI does not read")
    try:
        rows = _query(conn, "SELECT path FROM finish_changes_v1 "
                            "WHERE run_id=? ORDER BY path", (run_id,))
    except sqlite3.Error as exc:
        return None, f"finish_changes_v1 unreadable: {exc}"
    return [r["path"] for r in rows], "finish_changes_v1 in harness.sqlite"


def _job_label(command_json) -> str | None:
    """One-line command summary from a jobs row's command_json
    ({"command": [script] or script, "cwd": ..., "shell": ...})."""
    if not isinstance(command_json, str):
        return None
    try:
        payload = json.loads(command_json)
    except json.JSONDecodeError:
        return None
    command = payload.get("command") if isinstance(payload, dict) else None
    if isinstance(command, list) and command:
        command = command[0]
    if not isinstance(command, str) or not command.strip():
        return None
    label = " ".join(command.split())
    return label[:120] + ("…" if len(label) > 120 else "")


def live_jobs_for_run(conn, conversation_id: str, run_id, since):
    """Live (non-terminal) background jobs belonging to this run.
    Jobs live in a SEPARATE jobs.sqlite3 beside harness.sqlite.

    Linkage (live schema, checker fix): run_job_links_v1 in
    harness.sqlite links job_id -> run_id exactly (tooling.link_job
    writes it whenever a job starts in a run context). When that
    table exists it governs, mirroring the harness's own
    run_review.review_jobs semantics:
      - a job linked to THIS run belongs to this run;
      - a job linked to a DIFFERENT run NEVER belongs to this run;
      - a job with NO run_job_links_v1 row falls back to the
        conversation link (job_links) plus the created-at window
        filter (created at/after the queue row).
    Only when run_job_links_v1 does not exist at all is the plain
    conversation+window fallback used (the v3 staging shape).
    live_jobs_source states precisely which basis was used.
    Returns (list_or_None, source): None + why when the second DB or
    the link tables are missing/unreadable — never a crash."""
    jobs_path = find_data_dir() / "jobs.sqlite3"
    if not jobs_path.is_file():
        return None, f"jobs.sqlite3 not present in {jobs_path.parent}"
    has_run_links = _table_exists(conn, "run_job_links_v1")
    has_job_links = _table_exists(conn, "job_links")
    if not has_run_links and not has_job_links:
        return None, ("neither run_job_links_v1 nor job_links table "
                      "present in harness.sqlite")
    linked_this = set()
    linked_other = set()
    conv_ids = []
    try:
        if has_run_links:
            if run_id:
                linked_this = {r["job_id"] for r in _query(
                    conn, "SELECT job_id FROM run_job_links_v1 "
                          "WHERE run_id=?", (run_id,)) if r.get("job_id")}
                linked_other = {r["job_id"] for r in _query(
                    conn, "SELECT job_id FROM run_job_links_v1 "
                          "WHERE run_id IS NOT NULL AND run_id<>?",
                    (run_id,)) if r.get("job_id")}
            else:
                linked_other = {r["job_id"] for r in _query(
                    conn, "SELECT job_id FROM run_job_links_v1")
                    if r.get("job_id")}
        if has_job_links:
            link_cols = _columns(conn, "job_links")
            if "run_id" in link_cols and run_id and not has_run_links:
                linked_this |= {r["job_id"] for r in _query(
                    conn, "SELECT job_id FROM job_links WHERE run_id=?",
                    (run_id,)) if r.get("job_id")}
            if "conversation_id" in link_cols:
                conv_ids = [r["job_id"] for r in _query(
                    conn, "SELECT job_id FROM job_links "
                          "WHERE conversation_id=?", (conversation_id,))
                    if r.get("job_id")]
            elif not has_run_links and not linked_this:
                return None, ("job_links has neither a run_id nor a "
                              "conversation_id column")
    except sqlite3.Error as exc:
        return None, f"job link tables unreadable: {exc}"
    job_ids = sorted(linked_this | set(conv_ids))
    if has_run_links:
        basis = "run_job_links_v1"
    elif linked_this:
        basis = "job_links.run_id"
    else:
        basis = "conversation+window fallback (no run_job_links_v1)"
    if not job_ids:
        return [], f"jobs.sqlite3 via {basis}"
    try:
        jconn = sqlite3.connect(f"file:{jobs_path}?mode=ro", uri=True,
                                timeout=5.0)
        jconn.row_factory = sqlite3.Row
        try:
            if not _table_exists(jconn, "jobs"):
                return None, "jobs table not present in jobs.sqlite3"
            marks = ",".join("?" * len(job_ids))
            jrows = [dict(r) for r in jconn.execute(
                f"SELECT * FROM jobs WHERE job_id IN ({marks})", job_ids)]
        finally:
            jconn.close()
    except (sqlite3.Error, OSError) as exc:
        return None, f"jobs.sqlite3 unreadable: {exc}"
    jobs = []
    used_unlinked = False
    for row in jrows:
        state = row.get("state")
        if state in JOB_TERMINAL_STATES:
            continue
        job_id = row.get("job_id")
        if has_run_links and job_id not in linked_this:
            if job_id in linked_other:
                continue  # run-linked to a DIFFERENT run: never ours
            # No run_job_links_v1 row at all: conversation + window
            # fallback, mirroring run_review.review_jobs.
            created = row.get("created")
            if (since is not None and isinstance(created, (int, float))
                    and created < since - 1.0):
                continue  # in the conversation, but predates this run
            used_unlinked = True
        elif not has_run_links and not linked_this:
            created = row.get("created")
            if (since is not None and isinstance(created, (int, float))
                    and created < since - 1.0):
                continue  # conversation-linked, but predates this run
        jobs.append({"id": job_id, "state": state,
                     "label": _job_label(row.get("command_json"))})
    jobs.sort(key=lambda j: str(j.get("id")))
    if has_run_links and used_unlinked:
        basis = "run_job_links_v1 + unlinked in window"
    return jobs, f"jobs.sqlite3 via {basis}"


def enrich_held(conn, out: dict, row: dict) -> None:
    """Wave 4 (Bug 8): a held/interrupted snapshot carries the work —
    reason (best-effort), the partial reply labelled as such, the
    run's changed files, and its live jobs. Every read is defensive:
    a missing table/DB degrades to an explicit null + source note."""
    conversation_id = out["conversation_id"]
    run_id = row.get("run_id")
    reason, reason_source = event_reason(conn, conversation_id, run_id)
    out["reason"] = reason
    out["reason_source"] = reason_source
    partial_text = latest_reply(conn, conversation_id, row["created"])
    out["partial"] = bool(partial_text and partial_text.strip())
    out["partial_reply"] = partial_text if out["partial"] else None
    files, files_source = changed_files_for_run(conn, run_id)
    out["changed_files"] = files
    out["changed_files_source"] = files_source
    jobs, jobs_source = live_jobs_for_run(conn, conversation_id, run_id,
                                          row["created"])
    out["live_jobs"] = jobs
    out["live_jobs_source"] = jobs_source


def snapshot(conn, conversation_id: str, queue_id: str) -> dict:
    row = queue_row(conn, conversation_id, queue_id)
    if row is None:
        raise LookupError("unknown queue_id for this conversation")
    state = run_state(conn, row.get("run_id"))
    out = {"queue_id": queue_id, "conversation_id": conversation_id,
           "queue_state": row["state"], "run_id": row.get("run_id"),
           "run_state": state}
    if state in DONE_RUN_STATES:
        out["reply"] = latest_reply(conn, conversation_id, row["created"])
        if _reply_is_empty(out["reply"]):
            out["reply_empty"] = True
            cont = continuation_pending(conn, conversation_id,
                                        row.get("run_id"))
            if cont["pending"]:
                # Not done: a visual continuation run is still working;
                # its reply is the deliverable when it lands.
                out["done"] = False
                out["continuation_pending"] = True
                out["continuation"] = cont
            else:
                out["done"] = True
        else:
            out["done"] = True
    elif row["state"] == "unknown" or state in FAILED_RUN_STATES:
        out["done"] = False
        out["held"] = True
        enrich_held(conn, out, row)
    else:
        out["done"] = False
    return out


# ---------------------------------------------------------------- commands

def cmd_conversations(_args) -> int:
    conn = open_db()
    rows = _query(conn, "SELECT c.id,c.title,c.project_id,p.name AS project,p.root "
                        "FROM conversations c LEFT JOIN projects p ON p.id=c.project_id "
                        "WHERE coalesce(c.archived,0)=0 ORDER BY c.created")
    print(json.dumps(rows, indent=2))
    return 0


def admit(text: str, conversation_id: str, request_id: str) -> dict:
    """Send one request to the running MuseBridge app. Returns the IPC
    response dict ({"ok": True, "queue_id": ...} or {"ok": False, ...})."""
    prefixed = ("[musebridge-cli request " + request_id + "] Sent by a local agent "
                "program on this PC through MuseBridge. Reply in this "
                "conversation with the result; your reply text is returned to "
                "the caller as the deliverable. For long-running work, do "
                "not block the turn on one long command: run it as a "
                "background job, poll it, reply in stages, and write the "
                "deliverable to a file, replying with the file path plus a "
                "summary.\n\n" + text)
    try:
        return send_request({"op": "call",
                             "conversation_id": conversation_id,
                             "text": prefixed,
                             "request_id": request_id})
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError,
            TimeoutError, EOFError) as exc:
        # Transport drop: the connection broke before admission was
        # confirmed. The request may or may not have been admitted, but
        # retrying with the same request_id is safe — the queue
        # deduplicates on it and returns the original queue_id. This is
        # NOT a refusal, so it must not surface as exit 4.
        return {"ok": False, "error_kind": "transport", "retryable": True,
                "request_id": request_id, "queue_id": None,
                "error": f"{type(exc).__name__}: {exc}"}
    except (FileNotFoundError, RuntimeError) as exc:
        # MuseBridge is not running / its endpoint does not exist.
        return {"ok": False, "error_kind": "refused", "retryable": False,
                "request_id": request_id,
                "error": f"{type(exc).__name__}: {exc}"}
    except Exception as exc:
        # Fail closed: anything unclassified is treated as a refusal.
        return {"ok": False, "error_kind": "refused", "retryable": False,
                "request_id": request_id,
                "error": f"{type(exc).__name__}: {exc}"}


def poll_result(conversation_id: str, queue_id: str, timeout: float):
    """Wait for a queued request. Returns (snapshot_or_None, kind) with
    kind in {"done", "held", "timeout", "unknown", "empty"}.

    Wave 2 (Bug 9): a snapshot that is done-but-empty is not returned
    as done. While a visual continuation is pending the snapshot is
    simply not done and polling continues as usual; with no
    continuation, polling continues for a short grace window
    (EMPTY_REPLY_GRACE_S) in case the reply row lands late, and only
    then is the finished-empty verdict ("empty") returned."""
    deadline = time.monotonic() + timeout
    conn = open_db()
    empty_since = None
    while True:
        try:
            snap = snapshot(conn, conversation_id, queue_id)
        except LookupError:
            return None, "unknown"
        if snap.get("done") and not snap.get("reply_empty"):
            return snap, "done"
        if snap.get("held"):
            return snap, "held"
        now = time.monotonic()
        if snap.get("done") and snap.get("reply_empty"):
            if empty_since is None:
                empty_since = now
            if now >= min(deadline, empty_since + EMPTY_REPLY_GRACE_S):
                return snap, "empty"
        else:
            empty_since = None
        if now >= deadline:
            return snap, "timeout"
        time.sleep(EMPTY_POLL_INTERVAL_S)


def settle_empty(conversation_id: str, queue_id: str, snap: dict) -> dict:
    """Grace re-check for a one-shot read (musebridge result) that found a
    finished-but-empty run: re-read for up to EMPTY_REPLY_GRACE_S in
    case the reply row lands late. Returns the freshest snapshot —
    which may have gained a reply, become held, or show a continuation
    now pending (still working; the caller reports it as not done)."""
    deadline = time.monotonic() + EMPTY_REPLY_GRACE_S
    conn = open_db()
    current = snap
    while time.monotonic() < deadline:
        time.sleep(EMPTY_POLL_INTERVAL_S)
        current = snapshot(conn, conversation_id, queue_id)
        if current.get("held"):
            return current
        if current.get("done") and not current.get("reply_empty"):
            return current
        if not current.get("done"):
            return current  # a continuation appeared; still working
        # else: still finished-empty — keep waiting out the grace window
    return current


EMPTY_REPLY_ERROR = ("run finished but produced no reply text; the task "
                     "did run — check the conversation and the project "
                     "files before deciding, and do not blindly resend")


def cmd_call(args) -> int:
    request_id = args.request_id or uuid.uuid4().hex
    conversation_id = resolve_conversation(args.conversation)
    if conversation_id is None:
        print(json.dumps({"ok": False, "error": NO_CONVERSATION,
                          "request_id": request_id}))
        return 5
    response = admit(args.text, conversation_id, request_id)
    if not response.get("ok"):
        out = dict(response)
        out.setdefault("request_id", request_id)
        print(json.dumps(out))
        return 6 if response.get("error_kind") == "transport" else 4
    queue_id = response["queue_id"]
    print(json.dumps({"ok": True, "queue_id": queue_id,
                      "request_id": request_id, "state": "pending"}),
          flush=True)
    if not args.wait:
        return 0
    try:
        return wait_for_result(conversation_id, queue_id, args.timeout,
                               request_id)
    except (RuntimeError, OSError) as exc:
        # Admitted, then the poll phase failed: the outcome is unknown,
        # not refused. Exit 3 with both ids so the caller can inspect.
        print(json.dumps({"ok": False, "held": True,
                          "error": f"{type(exc).__name__}: {exc}",
                          "queue_id": queue_id, "request_id": request_id}))
        return 3


def cmd_exec(args) -> int:
    """Codex-style form: wait, then print ONLY the reply text to stdout.
    Everything else (errors, timeout/held snapshots with the queue_id a
    caller needs to poll) goes to stderr."""
    request_id = args.request_id or uuid.uuid4().hex
    conversation_id = resolve_conversation(args.conversation)
    if conversation_id is None:
        print(json.dumps({"ok": False, "error": NO_CONVERSATION,
                          "request_id": request_id}), file=sys.stderr)
        return 5
    response = admit(args.text, conversation_id, request_id)
    if not response.get("ok"):
        out = dict(response)
        out.setdefault("request_id", request_id)
        print(json.dumps(out), file=sys.stderr)
        return 6 if response.get("error_kind") == "transport" else 4
    queue_id = response["queue_id"]
    try:
        snap, kind = poll_result(conversation_id, queue_id, args.timeout)
    except (RuntimeError, OSError) as exc:
        # Admitted, then the poll phase failed: the outcome is unknown,
        # not refused. Exit 3 with both ids so the caller can inspect.
        print(json.dumps({"ok": False, "held": True,
                          "error": f"{type(exc).__name__}: {exc}",
                          "queue_id": queue_id, "request_id": request_id}),
              file=sys.stderr)
        return 3
    if kind == "done":
        print_reply(snap.get("reply"))
        return 0
    if kind == "empty":
        print(json.dumps({"ok": False, "error_kind": "empty_reply",
                          "error": EMPTY_REPLY_ERROR,
                          "request_id": request_id, **snap}, indent=2),
              file=sys.stderr)
        return 7
    if kind == "unknown":
        print(json.dumps({"ok": False, "error": "unknown queue_id for this conversation",
                          "queue_id": queue_id, "request_id": request_id}),
              file=sys.stderr)
        return 5
    print(json.dumps({"ok": False, "held": kind == "held",
                      "timeout": kind == "timeout",
                      "request_id": request_id, **snap}, indent=2),
          file=sys.stderr)
    return 3 if kind == "held" else 2


def wait_for_result(conversation_id: str, queue_id: str, timeout: float,
                    request_id: str | None = None) -> int:
    snap, kind = poll_result(conversation_id, queue_id, timeout)
    if kind == "done":
        print(json.dumps({"ok": True, **snap}, indent=2))
        return 0
    if kind == "empty":
        print(json.dumps({"ok": False, "error_kind": "empty_reply",
                          "error": EMPTY_REPLY_ERROR,
                          "request_id": request_id, **snap}, indent=2))
        return 7
    if kind == "unknown":
        print(json.dumps({"ok": False, "error": "unknown queue_id for this conversation",
                          "queue_id": queue_id, "request_id": request_id}))
        return 5
    if kind == "held":
        print(json.dumps({"ok": False, "held": True,
                          "request_id": request_id, **snap}, indent=2))
        return 3
    print(json.dumps({"ok": False, "timeout": True,
                      "request_id": request_id, **snap}, indent=2))
    return 2


def cmd_status(args) -> int:
    conversation_id = resolve_conversation(args.conversation)
    if conversation_id is None:
        print(json.dumps({"ok": False, "error": NO_CONVERSATION}))
        return 5
    conn = open_db()
    try:
        print(json.dumps(snapshot(conn, conversation_id, args.queue_id), indent=2))
    except LookupError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 5
    return 0


def cmd_result(args) -> int:
    conversation_id = resolve_conversation(args.conversation)
    if conversation_id is None:
        print(json.dumps({"ok": False, "error": NO_CONVERSATION}))
        return 5
    conn = open_db()
    try:
        snap = snapshot(conn, conversation_id, args.queue_id)
    except LookupError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 5
    if snap.get("done") and snap.get("reply_empty"):
        # Same grace window as the waiting paths: the reply row may
        # land a moment after the run state does.
        snap = settle_empty(conversation_id, args.queue_id, snap)
    if snap.get("done"):
        if snap.get("reply_empty"):
            print(json.dumps({"ok": False, "error_kind": "empty_reply",
                              "error": EMPTY_REPLY_ERROR, **snap},
                             indent=2))
            return 7
        print_reply(snap.get("reply"))
        return 0
    print(json.dumps(snap, indent=2))
    return 3 if snap.get("held") else 2


_ADMIT_PREFIX_RE = re.compile(r"^\[musebridge-cli request [^\]]*\].*?\n\n",
                              re.DOTALL)


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n…[truncated, {len(text)} chars total]"


def original_task_text(conn, conversation_id: str, queue_id: str,
                       row: dict) -> str | None:
    """Recover the interrupted request's task text: the queue row's
    stored text (with this CLI's admit prefix stripped) first, else
    the earliest 'You' message at/after the queue row was created."""
    if _table_exists(conn, "request_queue_v1") \
            and "text" in _columns(conn, "request_queue_v1"):
        try:
            rows = _query(conn, "SELECT text FROM request_queue_v1 "
                                "WHERE id=? AND conversation_id=?",
                          (queue_id, conversation_id))
        except sqlite3.Error:
            rows = []
        if rows and isinstance(rows[0].get("text"), str):
            text = _ADMIT_PREFIX_RE.sub("", rows[0]["text"], count=1)
            return text.strip() or rows[0]["text"]
    try:
        rows = _query(conn, "SELECT text FROM messages "
                            "WHERE conversation_id=? AND role='You' "
                            "AND created>=? ORDER BY created ASC LIMIT 1",
                      (conversation_id, row["created"] - 1.0))
    except sqlite3.Error:
        rows = []
    return rows[0]["text"] if rows else None


def build_resume_text(conn, conversation_id: str, queue_id: str,
                      snap: dict) -> str:
    """The continuation request for `musebridge resume`: identifies itself
    as a resume, carries everything the held snapshot knows (reason,
    partial reply, changed files, live jobs), instructs Atlas to
    re-check state and reattach jobs before doing anything new, and
    restates the original task."""
    row = queue_row(conn, conversation_id, queue_id) or {}
    lines = [
        "This is a RESUME of an interrupted Atlas request — the earlier "
        "run was interrupted before it could finish or reply.",
        f"Previous queue_id: {queue_id}",
        f"Previous run_id: {snap.get('run_id')}",
    ]
    reason = snap.get("reason")
    if reason:
        source = snap.get("reason_source") or "recorded"
        lines.append(f"Interruption reason ({source}): {reason}")
    else:
        lines.append("Interruption reason: none was recorded.")
    if snap.get("partial") and snap.get("partial_reply"):
        lines.append("Partial reply text from the interrupted run "
                     "(PARTIAL — it may be incomplete):")
        lines.append(_truncate(snap["partial_reply"], 2000))
    files = snap.get("changed_files")
    if files:
        lines.append("Files the interrupted run had already changed:")
        lines.extend(f"- {path}" for path in files)
    elif files is None:
        lines.append("Changed-files list for the interrupted run is "
                     f"unavailable ({snap.get('changed_files_source')}).")
    else:
        lines.append("No changed files were recorded for the "
                     "interrupted run.")
    jobs = snap.get("live_jobs")
    if jobs:
        lines.append("These background jobs from the interrupted run "
                     "are still live. Check on them and reattach/report "
                     "their results BEFORE starting anything new — do "
                     "not duplicate their work:")
        for job in jobs:
            label = job.get("label") or "(command summary unavailable)"
            lines.append(f"- job {job.get('id')} [{job.get('state')}]: "
                         f"{label}")
    elif jobs is None:
        lines.append("Live background jobs from the interrupted run "
                     "could not be listed "
                     f"({snap.get('live_jobs_source')}).")
    else:
        lines.append("No live background jobs remain from the "
                     "interrupted run.")
    lines.append("Before continuing, re-check the current state of "
                 "the worktree/project files — they may have changed "
                 "since the interruption — then continue the original "
                 "task:")
    original = original_task_text(conn, conversation_id, queue_id, row)
    if original:
        lines.append(_truncate(original, 4000))
    else:
        lines.append("(The original task text could not be recovered "
                     "from the queue row or the conversation; inspect "
                     "the conversation history above for it.)")
    return "\n".join(lines)


def cmd_resume(args) -> int:
    """Wave 4 (Bug 8): caller-initiated resume of a held/interrupted
    request. Admits a NEW request with a NEW request_id carrying the
    old run's context — the old queue row is never requeued or
    replayed (queue no-replay + request_id dedup make that unsafe)."""
    request_id = uuid.uuid4().hex
    conversation_id = resolve_conversation(args.conversation)
    if conversation_id is None:
        print(json.dumps({"ok": False, "error": NO_CONVERSATION,
                          "request_id": request_id}))
        return 5
    conn = open_db()
    try:
        snap = snapshot(conn, conversation_id, args.queue_id)
    except LookupError as exc:
        print(json.dumps({"ok": False, "error": str(exc),
                          "request_id": request_id}))
        return 5
    if not snap.get("held"):
        print(json.dumps({"ok": False,
                          "error": "only a held/interrupted request can "
                                   "be resumed; inspect it with "
                                   "`musebridge status` first",
                          "queue_id": args.queue_id,
                          "request_id": request_id,
                          "run_state": snap.get("run_state"),
                          "done": snap.get("done")}))
        return 5
    text = build_resume_text(conn, conversation_id, args.queue_id, snap)
    response = admit(text, conversation_id, request_id)
    if not response.get("ok"):
        out = dict(response)
        out.setdefault("request_id", request_id)
        out["resumed_from"] = args.queue_id
        print(json.dumps(out))
        return 6 if response.get("error_kind") == "transport" else 4
    new_queue_id = response["queue_id"]
    print(json.dumps({"ok": True, "queue_id": new_queue_id,
                      "request_id": request_id,
                      "resumed_from": args.queue_id,
                      "state": "pending"}), flush=True)
    if not args.wait:
        return 0
    try:
        return wait_for_result(conversation_id, new_queue_id,
                               args.timeout, request_id)
    except (RuntimeError, OSError) as exc:
        print(json.dumps({"ok": False, "held": True,
                          "error": f"{type(exc).__name__}: {exc}",
                          "queue_id": new_queue_id,
                          "request_id": request_id}))
        return 3


def cmd_config_set_default(args) -> int:
    config = load_config()
    config["default_conversation"] = args.conversation
    path = save_config(config)
    print(json.dumps({"ok": True, "default_conversation": args.conversation,
                      "config": str(path)}))
    return 0


def cmd_config_show(args) -> int:
    print(json.dumps({"default_conversation": resolve_conversation(None),
                      "config": str(config_path()),
                      "stored": load_config()}, indent=2))
    return 0


def main(argv=None) -> int:
    _force_utf8_stdio()
    parser = _ArgumentParser(
        prog="musebridge",
        description="Ask Atlas (Muse) for work through the running "
                    "MuseBridge app on this PC. The reply in the dedicated "
                    "MuseBridge conversation is the deliverable.",
        epilog=USAGE_RULES)
    sub = parser.add_subparsers(dest="command", required=True,
                                parser_class=_ArgumentParser)

    sub.add_parser("conversations").set_defaults(fn=cmd_conversations)

    conv_help = ("dedicated MuseBridge conversation id (not main); "
                 "defaults to MUSEBRIDGE_CONVERSATION_ID or the configured "
                 "default from `musebridge config set-default`")

    p_exec = sub.add_parser("exec", help="call Atlas, wait, and print only "
                                         "the reply text to stdout")
    p_exec.add_argument("text")
    p_exec.add_argument("--conversation", default=None, help=conv_help)
    p_exec.add_argument("--timeout", type=float, default=600.0)
    p_exec.add_argument("--request-id", default=None,
                        help="idempotency key; reuse the same value to retry safely")
    p_exec.set_defaults(fn=cmd_exec)

    p_call = sub.add_parser("call")
    p_call.add_argument("text")
    p_call.add_argument("--conversation", default=None, help=conv_help)
    p_call.add_argument("--wait", action="store_true")
    p_call.add_argument("--timeout", type=float, default=600.0)
    p_call.add_argument("--request-id", default=None,
                        help="idempotency key; reuse the same value to retry safely")
    p_call.set_defaults(fn=cmd_call)

    for name, fn in (("status", cmd_status), ("result", cmd_result)):
        p = sub.add_parser(name)
        p.add_argument("queue_id")
        p.add_argument("--conversation", default=None, help=conv_help)
        p.set_defaults(fn=fn)

    p_resume = sub.add_parser("resume", help="resume a held/interrupted "
                                             "request as a new request "
                                             "carrying the old run's "
                                             "context")
    p_resume.add_argument("queue_id")
    p_resume.add_argument("--conversation", default=None, help=conv_help)
    p_resume.add_argument("--wait", action="store_true")
    p_resume.add_argument("--timeout", type=float, default=600.0)
    p_resume.set_defaults(fn=cmd_resume)

    p_config = sub.add_parser("config", help="read or set the CLI's "
                                             "configured default conversation")
    config_sub = p_config.add_subparsers(dest="config_command", required=True,
                                         parser_class=_ArgumentParser)
    p_set = config_sub.add_parser("set-default")
    p_set.add_argument("--conversation", required=True,
                       help="dedicated MuseBridge conversation id (not main)")
    p_set.set_defaults(fn=cmd_config_set_default)
    config_sub.add_parser("show").set_defaults(fn=cmd_config_show)

    args = parser.parse_args(argv)
    try:
        return args.fn(args)
    except BrokenPipeError:
        # The reader of our stdout closed the pipe early (e.g.
        # `musebridge exec ... | head`). That is a local output failure, not
        # a refusal (4) and not the IPC transport (6): silence the
        # broken stream the CPython-documented way and return the
        # documented local-fatal code 1, with no traceback.
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except (AttributeError, ValueError, OSError):
            pass
        return 1
    except RuntimeError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), flush=True)
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
