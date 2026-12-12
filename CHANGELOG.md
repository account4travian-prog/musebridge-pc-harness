# Changelog

This project does not use formal releases yet. The working tree is a
functional development build (candidate 0.8.0) in daily use by its owner;
entries below are dated snapshots of what the public tree contains.

## 2026-12-11

Refreshed from the private working tree (branch `codex/parallel-chats`,
HEAD c848a84b, 2026-12-07, plus uncommitted work; the `musebridge` CLI file is
the 2026-12-11 build (bug-fix Waves 1, 2 and 4), deployed to the PC the
same day). 73 files added and 53 changed against the 2026-11-16 public
tree.

### Added
- **The `musebridge` command-line client** (`musebridge/musebridge_cli.py`,
  `musebridge_ipc.py`, `musebridge_protocol.py`): an outside agent or script can hand
  work to the harness over a named-pipe IPC channel and collect the reply,
  with no access to pairing credentials. The protocol module is stdlib-only
  (no Qt). Exit codes are a documented contract (0 reply finished, 1 local
  fatal or closed stdout pipe, 2 timeout, 3 held or unknown outcome,
  4 refused or unreachable, 5 bad arguments, 6 transport drop during
  admission, 7 run finished but produced no reply text), and every call
  carries a caller-generated request id the harness deduplicates on, so
  retrying a call after a dropped connection returns the original queue
  entry instead of sending twice. The CLI forces UTF-8 stdio (a non-ASCII
  reply crashed it under the Windows console code page), handles a closed
  stdout pipe, and reports the request id on failure paths. Completion is
  continuation-aware (a turn that ends in a visual check is not reported
  as done until its continuation run replies), held snapshots carry the
  reason, any partial reply, changed files and live jobs, and
  `musebridge resume` re-attaches to interrupted work under a new request id.
- **Local inbox (MB-38):** a file-backed local inbox with client and UI
  modules, so agents on the same machine can leave work and results for
  each other without a network service.
- **Modern web UI:** a rewritten HTML/JS interface alongside the desktop
  window, plus remote mode and Android chat sync (`avatar_sync.py`).
- **Business profiles (MB-44 to MB-48):** profile pages, check-ins
  (`check_ins.py`) and auto-run (`auto_run.py`).
- **Workspace and run review (MB-39 to MB-43):** run review surfaces, diff
  highlighting (`diff_highlight.py`) and a command palette
  (`command_palette.py`).

### Changed
- **Companion, phase 2:** the floating companion gained a perching and
  ducking engine (`companion_engine.py`, `companion_overlay.py`) and
  rate-limited `companion.*` tools (`companion_tools.py`).
- **Visual grants persist:** screen-look permissions are now stored in a
  `visual_grants_v1` table and survive restarts, replacing the in-memory
  grants of the previous snapshot.
- **Performance and polish:** the 2 FPS SQL/UI freeze is fixed, Business
  pages load lazily, and the disappearing-companion ducking behavior is
  corrected (HEAD c848a84b).

## 2026-11-16

Refreshed to candidate 0.8.0: concurrent-chat isolation, the Windows
capture geometry fix, safe run recovery, and the floating companion widget
(MB-36/MB-37: the agent's avatar on the desktop, hover controls, compact
quick-chat composer). 699 files; 126 changed against the first source
publication.

## 2026-11-13

First publication of the full source tree (638 files): the PySide6 desktop
app, local tool layer, ESP32 serial-BLE provisioning frontend and firmware,
the evaluation harness, and the design and evidence records. An earlier
same-day revision had published only the design documents; the source tree
superseded it.
