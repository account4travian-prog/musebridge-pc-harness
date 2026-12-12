# MuseBridge workspace review and first improvements

November 17, 2026. Working tree on `codex/parallel-chats`, based on `6d176a2`.

## Current state

MuseBridge 0.8.0 already supports dedicated project chats, bounded parallel work,
project-scoped file and shell tools, owned terminals, plans, goals, queues, worktrees,
change review and recovery, browser and desktop tools, voice, and a floating Muse agent
companion. The dedicated-chat overlap and local inbox have live evidence. The
Notepad Save As, microphone, Teach v2, and ordinary-use acceptance are still open.
The frozen evaluation finished 11 of 12 tasks and retained all nine baseline
successes. Calls fell from 206 to 123, including the incomplete desktop task.
[Candidate evaluation](HARNESS-1.0.md) and [current owner checks](../docs/OWNER-ACCEPTANCE-2026-11-16.md).

| Reference | What MuseBridge can apply | Current gap |
|---|---|---|
| Claude Code | Put follow-ups, interruption, and file review in the normal conversation workflow. Make recovery discoverable from a turn. [Interactive controls](https://code.claude.com/docs/en/interactive-mode), [checkpoints](https://code.claude.com/docs/en/checkpointing) | Queue and Stop Work now have direct controls. Plans are a raw Markdown editor and Changes still shows a plain unified diff with a separate restore action. |
| Codex | Make parallel work legible across threads, and put a thread's scope, working tree, diff and verification beside the conversation. [Codex app](https://openai.com/index/introducing-the-codex-app/), [Codex app-server](https://developers.openai.com/blog/codex-as-a-platform) | All work opens an individual queue directly. Worktree setup, command output, file changes, and verification results still require separate views or dialogs. |
| DeepSeek Harness | Treat session events, tool results, and tool transport as explicit interfaces. Reuse the same recorded run data for interactive and programmatic use. [DeepSeek Harness architecture](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/architecture.md) | MuseBridge owns local tools, execution policy and its event projection. The Muse service owns the reasoning loop and remote context. Main lacks reliable request-parent linkage. Dedicated chats support attributable continuation under the existing routing rules. |

The project can target comparable Windows workflows with its own UI and
tool surface. Remote compaction, token use, and turn scheduling are provider
capabilities. Local timing and tool counts can be recorded independently.

## MB-39 implementation

- The dedicated-chat header shows sending, working, or uncertain delivery.
  Stop Work and Resume Work share a visible control. Held queues are resumed
  through Queue. The composer has separate Send and Queue actions.
- The sidebar shows work and queue state beside conversation titles and links
  directly to All work. The Queue tab shows the pending count. From All work,
  select a conversation and open its Queue directly. Main remains reachable from
  the Muse agent, and the overview's Main row opens the companion.
- Queue shows hold and delivery state above the list, keeps hold/resume separate
  from editing or cancelling a request, and prioritizes unresolved requests
  within its bounded history. New pending requests stay visible beyond 200
  historical rows. Unknown deliveries still follow the existing queue rules.
- Reply fragments reuse rendered history and cumulative updates are grouped on a
  40 ms timer. The first fragment and replacement text render immediately.
  Switching conversations discards the previous view's deferred paint.
  The Activity and Overview tables also skip repaint when their snapshots match.

The first pass targets Chat, Queue, and Overview. The workspace uses the existing
PySide6 shell and the Muse agent illustration with a distinct light lavender and ink
palette. A consistent treatment for Plan, Changes, Tasks, Terminal, Artifacts,
and settings is pending. The screen review found that the Changes table exposes
the data but gives additions, deletions and check outcomes little visual hierarchy.

## Reproduced performance and UI

Used the same interpreter with a disposable catalog and an offscreen Qt window.
The transcript fixture started from 80 Markdown messages and delivered three
bursts of 45 cumulative updates. Timings are dispatch cost including event
processing for the burst. The candidate's final render runs after the debounce
window. The benchmark waits for that render and checks the final text.

| Reading | Before, `6d176a2` | MB-39 |
|---|---:|---:|
| Median dispatch time across three bursts | 2,339.09 ms | 4.98 ms |
| Median time per update across the three runs | 49.19-53.89 ms | 0.00-0.01 ms |
| Markdown parses per burst, including deferred render | 3,645-3,735 | 1 |
| SQL statements per Chat refresh with 51 dedicated conversations | 52 | 1 |

These results measure a synthetic burst and idle Chat refresh. Qt still
composes a complete document at paint time. No change in real remote delivery
latency or model efficiency was measured. The local screenshot fixtures show
Chat at 960 by 720 and Queue and Overview at 1280 by 840.

```powershell
git worktree add --detach .local/mb39-before 6d176a2
.venv/Scripts/python.exe tools/benchmark_workspace.py --checkout .local/mb39-before
.venv/Scripts/python.exe tools/benchmark_workspace.py
.venv/Scripts/python.exe tools/preview_shell.py
```

Raw benchmark results are in `.local/mb39-benchmark-before.json` and
`.local/mb39-benchmark-after.json`. Before and after images are in
`.local/visual-review/`.

The final combined suite passed **756 tests, with five skipped** in 337.58 s.
The skips require Windows symlink privileges. The regression coverage checks
stream batching, final text and scroll position, chat switching with a deferred
paint, the direct Queue workflow, cross-chat draft preservation, and pending
or uncertain requests beyond the history limit. The JUnit receipt is
`.local/mb39-full-suite.xml` with SHA-256
`cae5dd7407be9f7ceee6e831b58da62ea5a071233590c8858e3295a90f85dad3`.

The updated app reopened connected on the secondary display. Native
accessibility exposed All work, Stop Work, Queue a follow-up and Send message.
The original foreground window, selected conversation and staged Notepad draft
were preserved. Read-back found no active run, send, pending queue item or
enabled inbox grant. Receipt `.local/mb39-atlas-review/updated-gui.json`.

## The Muse agent trial

The Muse agent reviewed five copied source files in one dedicated Read only conversation,
**The Muse agent review: workspace controls**. The controller used the production local
inbox and client. The one request was accepted pending and held at 4.01 s. The
controller resumed only its trial queue. Muse acknowledged at 6.13 s, called its
first tool at 41.74 s, and ended the turn at 80.24 s. Total elapsed time was
83.37 s. All eight calls succeeded, including one context call, one listing and
six reads. The Muse agent independently identified repeated Markdown and attachment
lookups and recommended aggregated queue and run status in the sidebar. Its
proposed fixture checks informed the transcript and cross-chat regressions.

The controller initially called the wrong Windows waiting API after requesting
the idle app close. It was corrected before the only submission. The trial
finished, deleted the temporary grant, and released the identity lock.
Read-back confirmed zero active runs, sending outbox rows, pending or sending
queue rows, and active inbox grants before reopening the GUI. The staged Notepad
draft hash and its selected conversation preference were preserved.
The prompt, tool outcomes, timestamps, reply and restoration record are in
`.local/mb39-atlas-review/`. This trial records one real workflow through the Muse agent.

## Follow-up selected from this review

[MB-40 through MB-43](MB-40-43-implementation.md) carry this work forward.

1. Carry run state into review. Bring verification, command exit codes, and
   file diffs together by run and use a readable checklist for Plans. Test an
   overlapping two-chat run where one has a failed check and the other a
   verified result, then open each result from All work. Use the real Notepad,
   voice, and Teach walkthrough for the separate release gates.
2. Reduce repeated reads and results on real Muse agent tasks. Replay a small
   matched development fixture and measure send to acknowledgment, acknowledgment
   to first tool, tool time, result bytes, calls, and verified completion.
   Trial bounded multi-file reads only if the repeated-read cost is confirmed.
   Record sample size and keep the frozen evaluation comparable.
3. Reduce command and workspace setup. Bring terminal, worktree creation, and
   review into a direct project workflow and make execution scope easy to
   identify before sending. Verify a new checkout to reviewed change journey,
   a restart with a held queue, and a narrow native window.
