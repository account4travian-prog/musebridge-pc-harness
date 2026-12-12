# Workspace implementation and validation

November 17, 2026. Working tree on `codex/parallel-chats`, based on `6d176a2`.
[Implementation plan](../HARNESS-UPGRADE-PLAN.md) and [prior workspace review](MB-39-workspace-review.md).

## Muse Wonder delegation

Meta documents multi-file coding, tool calls, multimodal inputs and long-running
agent work for Muse Wonder. Those specifications describe the Model API and
Muse Code. This campaign used the existing Muse agent session through the gadget
SDK. Local tool availability, output bounds, and attribution were measured
through MuseBridge. The measured scope is the trial workload on that connection.
[Model documentation](https://dev.meta.ai/docs/muse-wonder),
[Meta research announcement](https://research.meta.ai/blog/muse-wonder).

The Muse agent implemented a small diff-display helper in an isolated fixture. Its
19 tests passed there and again in an independent local rerun. The integrated
version keeps the Muse agent's formatting rules, simplifies the implementation, and
uses UTF-16 code-unit lengths for Qt so a non-BMP character at the end of an
added line also gets the intended color. That case has an integration test.
The Muse agent also supplied the live matched-read observations. This is evidence for
bounded coding, test execution and exact-output fixture work through the
current connection. Its judgments were checked against local files and receipts.

| Trial | Admitted | Acknowledged | First tool | Turn ended | Calls | Result bytes |
|---|---:|---:|---:|---:|---:|---:|
| MB-40 diff helper | 4.13 s | 6.39 s | 32.80 s | 92.41 s | 7 | 8,250 |
| MB-41 before | 1.96 s | 3.93 s | 46.18 s | 55.85 s | 4 | 1,822 |
| MB-41 after | 2.37 s | 3.73 s | 33.61 s | 38.59 s | 2 | 1,866 |

Times are seconds from each controller's start. The identical three-file prompt
asked the Muse agent to use the available read mode. Each answer exactly matched the
three fixture values in order. There were no failed calls. The Muse agent used three
individual reads before the change and one batch read afterward, plus one
context call in each trial. Response bytes increased by 44 across the whole
turn. The sum of file-read handler durations went from 0.177 s to 0.030 s.
With one run per condition and overlapping reads in the baseline,
the timing difference is descriptive. The counted call reduction is the measured
improvement for this task.

The production named pipe admitted each request as held. The controller resumed
only its dedicated trial, verified a terminal outcome, revoked the grant,
then released the saved identity. The app was reopened on its secondary
display. The source files, prompt, per-call timing, sanitized receipts and
controller state are under `.local/mb40-atlas-diff/`,
`.local/mb41-atlas-before/`, and `.local/mb41-atlas-after/`. The staged
Notepad draft and original selection matched on read-back.

## Implementation and test coverage

| Item | Implemented behavior | Verification |
|---|---|---|
| MB-40 | Changes selects one run and shows request check status, files and command output. All work and Plan link to review. Plan adds a rendered checklist. The Commands tab keeps exit status separate from change checks. | Two overlapping dedicated fixture runs keep diffs and command output separate. One check exits 7 and leaves pending file verification. A zero-exit check clears the other run's current revision, and another edit makes it stale. The selector opens historical and interrupted runs. Restore uses the existing policy and live-byte conflict guard. |
| MB-41 | `file.read` accepts `path` or `paths` of one to four files. The batch applies one line window per file with a shared response budget. The returned items preserve input order and carry per-file results. | The actual tool registration works on the live session. Fixtures exercise mixed success, missing and escaping paths, count and path limits, clipping with continuations, and same-chat edit receipts. Existing single-file callers retain their shape and behavior. |
| MB-42 | The workspace menu opens the project terminal, Git review, or run review, and creates an isolated worktree from a fresh branch name. Scope tooltips and Copy workspace path expose the exact checkout. | The UI creates a real disposable Git worktree, preserves the dirty source and its draft, starts the output-producing command in the isolated checkout, shows the resulting diff, and restores its queue as held on restart. |
| MB-43 | The candidate integrates the three changes and validates the native window. | Local and native runs are recorded below. The owner walkthrough remains the source for physical acceptance. |

Job-to-run links are additive. Older job records can be shown in Run review
when their existing request identifies exactly one run. Other history can
still be read from Activity and Jobs. Review loads detailed shadow diffs for
the selected file and keeps shell exit results separate from request-revision
checks. A verified task requires its configured acceptance check.

The initial test pass found an updated tool schema assertion and an older
Changes view assertion that referenced the previous status text. The tests
now exercise the new argument contract and check summary. The first 850×600
preview also showed that the composer crowded out the checklist and diff.
The composer now stays in Chat at that height and retains its draft across
navigation. Native fixtures rendered at 1280×840 and 850×600 on the secondary
display. Screenshots are under `.local/visual-review/`.

## Live run review smoke test

The Muse agent created a 20-byte fixture file and ran two PowerShell commands in the
same dedicated run. Read-back independently matched the file bytes, the failure
output and exit code 7, and the success output and exit code 0. Both job
records point to the same conversation and run. The successful check was
recorded against the current request revision. The view computes the check
projection when opened. The first independent query inspected the stored
projection before it had been computed, then the corrected read-only query
verified the source job record and its revision binding.

The live turn finished after 86.79 seconds from controller start. One
submission and four successful calls were recorded. Read-back found zero
enabled inbox grants. Native accessibility found the reopened app Connected
on the secondary display with Changes, Terminal, and Stop Work. The staged
Notepad draft and conversation selection survived the restart. The
conversation remains available as **The Muse agent verification: run evidence**.
Receipts are in `.local/mb43-atlas-live-review/` and
`.local/mb43-atlas-controller/`.

## Final test command

```powershell
.venv/Scripts/python.exe -m pytest -q --junitxml=.local/mb40-43-final.xml
.venv/Scripts/python.exe tools/preview_shell.py --secondary-screen
```

The final integrated suite completed with **767 passed, five skipped, zero
failed** in 312.87 s. The skips require Windows symlink privileges. JUnit
SHA-256 `0d8577a06e8036d3da890c9009e320ab043e0a78b08c97874a7827e45be97930`.
The final schema-specific check also passed 13 tests. Python compilation,
new local documentation links, plan ASCII and `git diff --check` passed.

MB-40 through MB-43 are implemented and verified within this campaign.
The candidate remains 0.8.0. The frozen comparison is the earlier 11/12,
and physical Notepad Save As, voice, Teach v2 and ordinary-use acceptance
continue in the [owner walkthrough](../docs/OWNER-ACCEPTANCE-2026-11-16.md).
