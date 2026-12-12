# Running MuseBridge

Open **MuseBridge Harness** from the desktop shortcut or Windows Start search. These entries open the current build on the secondary screen and connect using the saved pairing. If the harness is already open, the shortcut restores that window instead of creating another gadget connection. No startup-at-login service is installed.

`Install-MuseBridge-Shortcuts.ps1` creates or repairs those two current-user shortcuts. The alternative is `Start-MuseBridge.ps1 -Connect` in this project folder. The PowerShell launcher keeps its offline default when `-Connect` is omitted; then use the in-app connection indicator. Both launch methods keep the console hidden and use the secondary screen by default. Development can use `pythonw -m musebridge.app --secondary-screen --connect`. No public listener is installed; existing-window activation uses a current-user local pipe.

For development on the secondary monitor, use `pythonw -m musebridge.app --secondary-screen` (add `--connect` when needed). Placement happens before the window opens, avoids activation, and is saved on normal exit. This option exits without showing a window if no secondary monitor is available. Development and evaluation windows must stay on the secondary display, per the owner's 2026-11-12 instruction; browser fixtures run headlessly.

## Projects and conversations

### The Muse agent companion and Main

The Muse agent is a transparent floating cutout while MuseBridge is open. Idle shows a
small handle. Hover reveals chat, voice, activity and options. Click the avatar
or chat control for a compact **Main** composer; its plus menu offers image/file
attachments and real Main tools/controls. Escape collapses it without losing
the draft. The outward arrow opens full Main history, workspace and execution
profile. Main and the harness side chat keep independent drafts and replies.

The voice icon opens controls for an explicitly selected **dedicated** conversation.
Start the call there after its first confirmed text request; opening controls
does not open the microphone. Mute, interruption and Hang up are explicit. The
chosen voice target survives view changes. Main itself remains text-only.

Drag the Muse agent to move it. Right-click/options expose size, Reduce motion, static
image import, optional original **Portrait video animations**, position reset,
hide/recovery and global Stop Work/Resume. View -> Show Atlas recovers a hidden
pet. The original videos have opaque backgrounds; the default cutout uses a
small silent bob. Reduced motion is still; hidden playback stops. Minimize the
harness to keep the Muse agent available. Quitting saves both drafts and stops all owned
work/calls/windows. A reply animation is not verified task completion.

### Prepared owner checks

Application -> Owner checks (also in Atlas options) opens the real-test guide.
Preparation creates a disposable Desktop-control project, opens its unique empty
Notepad input on the secondary display, grants only that window for screenshots,
and drafts the desktop request. It sends nothing and opens no microphone.
Load the desktop prompt, Send in the harness, then foreground Notepad and leave
input idle. Voice controls select the same test chat. Check saved files and
record only actual observations. [Exact current steps](docs/OWNER-ACCEPTANCE-2026-11-16.md),
[current implementation evidence](evidence/MB-37b-compact-and-owner-checks.md).

### Dedicated project conversations

Use **Send** for a message and **Queue** or Ctrl+Shift+Enter for a follow-up.
The sidebar shows sending, working, queued, or uncertain delivery beside the
conversation. Open **All work** to check activity across conversations. Select a
row and choose **Open queue** to go directly to its pending requests.
**Stop Work** in the header pauses local work and holds queues.
**Resume Work** enables local work again. Use **Resume queue** in the Queue tab
to release that conversation's held delivery.

Use **Open run review** in All work or Plan to inspect the selected
conversation. The Changes tab follows the latest run by default. Choose an
earlier run to inspect its files, request check status, command output, and
exit codes. A zero exit code records a command result. A completed task also
depends on its configured checks. The Files panel shows a colored unified diff
and offers guarded restore for an eligible file.

The composer scope menu opens Terminal, Git review, and Run review. Choose
**Create isolated worktree**, enter a fresh branch name, and optionally enter
a base ref. The new conversation opens in the isolated checkout. Hover over
the project name or scope button for its exact path, or use **Copy workspace
path** in the scope menu. On a short window, switch back to Chat to reach the
composer. Its draft is retained as you browse the other tabs.

The current development build adds `shell.run` for commands and `shell.job` for
their running handles. Quick commands return output and exit code together;
commands exceeding 25 seconds continue as owned jobs. PowerShell, cmd and installed
Git Bash are supported. Existing `job.*` tools remain available during the upgrade.
Shell results are short by default; use the returned log handle for retained
output. Discarded middle output cannot be recovered. See the
[shell upgrade receipt](evidence/MB-26-shell.md) for validation and limitations.

`file.read` accepts `path` for one file or `paths` for one to four related
files. A batch shares the result budget and returns a separate item for each
requested file, in order. Each successfully read file retains its edit
version receipt. [Read and edit contract](docs/WINDOWS-WORKFLOW-CONTRACT.md).

Create a project from Application → New project or the folder icon. Each project has separate conversations; Main uses its explicitly attached PC workspace. Up to three dedicated project chats plus Main can remain live on one gadget connection. Switching views lets background work continue; the sidebar marks active requests as Working. Two chats can read one project, but only one run may write a given root (including aliases/nested roots) at a time. A second writer receives project_busy; use separate worktrees for independent writes. Archiving holds future queued/visual sends; restoring does not resume them. Instructions, drafts, plans, local projections and layout persist. Local transcripts do not replace Muse's remote history.

## Harness features in 0.6.0

- **Continuity:** project-scoped, source-linked decision/constraint/progress notes are append-only; corrections supersede prior notes. A handoff creates a new chat seeded with a bounded summary of plan, goal, tasks, verified checks, tracked changes and effective notes. It does not copy the transcript or hidden Muse state. The seed is consumed only after an acknowledged send. If local transcript projection or run tracking fails after server acknowledgment, MuseBridge retains the known acknowledged delivery, flags local tracking for inspection, and holds the queue; it does not report a false send failure or resend the message.
- **Request queue.** Requests deliver in order after the active dedicated turn settles. Restart and Stop Work hold delivery. The Queue tab shows pending and uncertain requests with the current hold state. Review, edit or cancel pending requests before resuming. Uncertain requests require inspection.
- **Local inbox.** **Queue → Local inbox** creates an opt-in grant for one dedicated conversation using a current-user local pipe. Copy the pipe name and one-time secret from the dialog. Regenerate replaces the secret, and Disable or Delete revokes admission. After restart, release held delivery using **Resume queue**. Local programs can enqueue requests and read their delivery state. At most four inboxes can exist, each accepting 30 new requests per rolling hour and subject to the queue's 100-pending cap.
- **Git:** project tools inspect status, diffs and branches and create isolated worktrees for separate conversations. They do not commit or push. Existing dirty work is protected; inspect the resulting worktree and current status.
- **Interactive terminal:** owned PowerShell runs in a ConPTY session with a native VT screen, colors, cursor positioning, alternate screen and journaled keyboard input. Click the screen for arrows/function keys/Ctrl chords. Fit-to-pane is on by default; turn it off for manual rows/columns. Uncertain input is not resent. This implements pyte’s VT subset, not every terminal protocol; mouse applications, images and host-control commands are not promised.
- **Hooks:** explicitly configured PowerShell hooks can run before/after work tools, after file edit, before verification, or when a run ends. Use exact tool filters; status/discovery/cancel controls stay usable. Before-tool checks gate execution (up to 8 seconds per call; a pending check prevents the original operation). Hook jobs bypass remote routing, preventing recursive hook dispatch. Commands receive bounded JSON metadata in `$env:MUSEBRIDGE_HOOK_CONTEXT` and run as your Windows account. Import hook-plugin JSON through Local lifecycle hooks, review its commands, then enable individual imported hooks; imports start disabled.
- **MCP:** configure local stdio servers and explicit per-tool read/project-write grants. Muse cannot enable servers or grant access. No OAuth flow is provided. Close integrations when finished.

These tools operate on the requesting chat's bound project; the viewed chat does not reroute background work. The binding is not an OS security sandbox. Inspect commands, grants, hook configuration, Git changes and terminal input before use.

The copyable stdlib client is `musebridge/inbox_client.py`. Call
`submit(pipe_name, secret, key, text, image_bytes=None, image_mime=None, timeout=5.0, inbox="Cards")`
or `status(pipe_name, secret, request_id, timeout=5.0, inbox="Cards")`. The `inbox` keyword
names the owner-created inbox on the shared pipe. Reusing a key returns the first
request even when the payload differs; keys never expire. Images are bytes plus
MIME type, validated without resizing; client paths are never accepted by the pipe.
For the CLI, set `MUSEBRIDGE_INBOX_SECRET` in the calling program's environment,
then use `python -m musebridge.inbox_client submit --pipe <copied-name> --inbox Cards
--key photo-1 --text-file question.txt` (optional `--image photo.jpg`). Do not put
the secret on the command line. To pipe the request text instead of using a
temporary file, pass `--text-file -` and send the text on standard input:

```powershell
# Replace the value with the pipe name copied from the Local inbox dialog.
$inboxPipe = 'MuseBridge-inbox-PASTE-COPIED-SUFFIX'
& {
    $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    'What should I do with this card?' | python -m musebridge.inbox_client submit --pipe $inboxPipe --inbox Cards --key question-2 --text-file -
}
```

The scoped `$OutputEncoding` setting makes Windows PowerShell send UTF-8 to the
client, including non-ASCII text. Standard input is read as UTF-8 bytes: an optional leading UTF-8 BOM is
accepted and stripped, non-ASCII text and newlines are preserved, and at most
60000 UTF-8 content bytes (excluding the BOM) are accepted. Oversized or
invalid UTF-8 input fails with the generic CLI error and sends no request.
`status` never reads standard input. The client raises `InboxUnavailable` when the pipe
is absent, busy beyond the timeout, or cannot finish the exchange. See the
[local inbox plan](docs/MB-38-LOCAL-INBOX.md) and [local evidence](evidence/MB-38-local-inbox.md).

## Existing workflows

**Plan** previews a readable Markdown checklist and provides a source editor and persistent goal state. Continue goal permits up to five explicit continuation rounds and stops on uncertainty, pause, blocking, disconnection or limit. Jobs shows journaled process output. Stop Work pauses new tools, cancels owned process trees, pauses goals and ends voice; disconnect does not necessarily stop an admitted job.

Browser tools use temporary headless Chromium contexts, separate from signed-in browsers. Desktop tools expose guarded UIA/window actions; invocation is not proof of desired result. Voice uses a separate SDK transport. Real speech, audio behavior and desktop-task acceptance remain pending owner review.

## Pairing and state

The already-paired board remains the pairing route; normal use needs no reflash or re-pair. Profile discovery can reuse an existing cached MSIX profile. Credential/identity material is protected with Windows DPAPI; harness databases in the user profile are not DPAPI-encrypted. Keep that profile private. No telemetry or public listener is implemented.

State normally lives in `%LOCALAPPDATA%\MuseBridge`. A launch from packaged Codex can resolve to its existing `Packages\OpenAI.Codex_*\LocalCache\Local\MuseBridge` location instead. Discovery reuses that directory directly, without copying credentials or creating a second identity. If multiple distinct profiles exist, startup refuses to merge them; set `MUSEBRIDGE_DATA_DIR` to the intended absolute directory before launching. Do not erase pairing/state to fix a path mismatch.

## Checks after file edits

Conversation actions -> **Checks after file edits...** lets you save a PowerShell check command and a project-relative glob (for example `**/*.py`). It is off by default; saving does not run anything. An enabled match uses the existing owned hook job with a ten-second timeout. Failed checks return their last twenty lines to Muse and leave the edit saved. Syntax warnings are best effort for small supported files; no warning is not proof the file is valid. See [edit-feedback limits and tests](evidence/MB-31a-edit-feedback.md).

Conversation actions -> **Finish-line verification...** saves a separate check command and the optional **Auto-check after changes** setting, off by default. After an attributed dedicated-chat request settles with unchecked file-tool edits, it queues one prompt asking Muse to run that command and address the result. Run review shows how many request changes still need checks. `bridge.context` reports `unverified_changes`. For current-revision coverage, a `shell.run` must start after the edits and finish with exit 0. A task check needs an accepted verification receipt.

The prompt shares the existing Queue and its holds. After restart, Stop Work, disconnect or archive, use **Resume queue** in Queue when ready. This also enables future prompts when the queue is empty. Switching views preserves delivery. There is at most one finish-line prompt per user request, including its screenshot and goal continuations. It occupies an existing goal round within the five-round cap. The prompt applies to dedicated chats. Run-end snapshots also report eligible shell-only changes. See [finish-line evidence](evidence/MB-31b-finish-line.md) and [recovery limits](evidence/MB-32-recovery.md).

## Development

Main now uses the dedicated `C:\Users\Example\Documents\MuseBridge\PC-Workspace` folder. Click the workspace button beside the composer to attach an existing workspace or choose a new folder for the same chat. Rebinding keeps the conversation and draft, refuses active local writes/jobs, and retires old requests. Commands run with your Windows user permissions; the folder is not an OS sandbox.

Application -> **Teach Muse this PC...** previews a short request to fetch the Windows skill and save it on Muse's VM. Click **Send skill request** once. When Muse confirms it actually saved version 2, reopen the dialog and click **Muse confirmed it saved this skill - record confirmation**. Merely sending the request does not mark the skill installed. Your composer and pending attachments are preserved. Version 1 was confirmed earlier; version 2 needs its own confirmation.

The first outgoing message per connection or scope change includes a short PC header. Each real connected request also supplies a short conversation/run binding so simultaneous chats can identify their work; follow-ups omit the unchanged environment header. Muse reads the full Markdown context through `bridge.context`, including saved project instructions and guarded `AGENTS.md`. These supplied IDs detect mismatched bookkeeping; the SDK cannot authenticate the originating chat of a tool callback.

Live Main-chat command execution is verified. Main's current upstream stream omits request linkage on replies and task status, so the harness cannot safely certify that a particular Main request finished. Use **New conversation** in the PC workspace for work that needs automatic goal/queue continuation. The existing Main chat remains usable for manual requests; a visible reply and successful command are separate from a verified finished goal.

```powershell
uv sync
.venv\Scripts\python.exe -m playwright install chromium
.venv\Scripts\python.exe -m pytest -q tests
```

Current test counts and live results are in the [closeout ledger](evidence/HARNESS-1.0.md). Older receipts retain their dated scope. No native Muse fork/steer/worker/compaction API is available through the pinned SDK; the handoff is an explicit summary-seeded new chat.
## Artifacts and attachments

The Artifacts tab stores immutable conversation-owned snapshots (8 MiB each, 64 MiB raw files per conversation). UTF-8 text, PDF and Word `.docx` documents can be previewed/attached and read by Muse in pages. Document parsing runs in bounded background processes: at most 100 PDF pages, 256 KiB extracted UTF-8, 8 seconds, two parsers and a Windows memory cap. Successful text is cached against the immutable snapshot; export preserves original bytes and SHA-256. Encrypted/scanned/unsupported documents return a clear limitation; no OCR, old `.doc`, macros or executable preview is provided. Pending document references go only with the next manual send, and block queueing until sent/removed.

Images still support explicit selection/paste. For a text-chat visual task, open Conversation actions → Automatic visual feedback, enable the project’s owned browser and/or choose one specific desktop window, then Apply. Desktop capture additionally requires Desktop control. Muse uses `screen.look` (compatible `vision.observe`), finishes its current turn, and receives the image as a labelled new turn in that same chat. It continues with the newly supplied run ID. A chain permits at most six images. Stop cancels pending images; disconnect/archive holds them; restart pauses grants. Switching views preserves delivery. Uncertain sends are never replayed. Machine images are resized to longest edge 1568 and encoded under 2 MiB, with optional reference labels and validated original-image-coordinate crops. Explicit owner attachments retain their original bytes. The voice channel does not use this text-image continuation adapter.

## Browser, desktop and recovery

Browser snapshots return bounded accessibility text and element references for the owned headless Chromium context. Desktop snapshots return window/process-scoped UIA references. Actions report concise changes; stale or wrong-chat references require a fresh snapshot. Desktop actions still require an idle unlocked session, the intended foreground window and allowed elevation. Mouse fallback rechecks activity immediately before input. Settings -> Windows OCR fallback enables OS OCR for unreadable windows (on by default); OCR text references are observations, not actionable UIA controls.

Changes includes eligible run-level shell changes as well as direct file checkpoints. Private bare-Git snapshots preserve bytes without touching the project's index/HEAD. Review before restoring. Restore refuses later file changes and different roots/chats, and preflights selected files before publishing. A multi-file restore can partially finish after I/O failure; inspect retained evidence before a deliberate retry. It cannot undo network/install/database effects, excluded files, effects outside the project or unknown runs. Snapshots skip links/junctions, ignored/private/build files and files over 8 MiB, with bounded candidate/byte limits. The folder is not an OS sandbox. See [the recovery receipt](evidence/MB-32-recovery.md).

## Overview

Overview lists runs/jobs/queues across conversations. Its desktop-notification checkbox is off by default. If enabled, generic completion/inspection notices use Windows notification-area balloons with an explicit no-sound flag and quiet-time behavior; Windows may suppress them. They never include transcript/command contents or raise the app automatically. Clicking a notice opens its conversation/Overview. Delivery is coalesced/rate-limited; startup history is not replayed. Closing the app removes its icon. In-app attention indicators remain a separate option. A completed reply is separate from verified task success.

## 2026-11-20 — background auto-run chats

An enabled auto-run queue with pending work can now open its background conversation through the normal bounded parallel-chat subscription path. If the connection or a chat slot is unavailable, activity records `auto_run.waiting`; caps, unknown requests, Stop Work and other queue guards still apply. `python -m musebridge.auto_run status` reads persisted policy and queue counts without modifying the catalog. Its `enabled` field is the saved auto-run preference, not the app's in-memory queue hold; `last_sent` is the timestamp of the last acknowledged queue send. Use `MUSEBRIDGE_DATA_DIR` to select a profile if more than one exists. See [MB-48 evidence](evidence/MB-48-auto-run-live.md).
