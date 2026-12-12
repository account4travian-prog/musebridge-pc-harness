# MB-38 live the Muse agent development trial - 2026-11-16

The owner requested a real, multistep development task on this PC through MuseBridge,
preferably improving MuseBridge itself. The trial succeeded. The Muse agent implemented
stdin support for the newly merged local-inbox CLI in an isolated checkout.
This is development and inbox-delivery evidence, not desktop/voice owner acceptance.

## Setup and fixed task

- Base: `6d176a2`, branch `codex/parallel-chats`.
- Isolated detached checkout: `.local/atlas-dev-stdin-20261116`.
- Dedicated conversation: **The Muse agent dev: inbox stdin trial**, in project
  **The Muse agent development trial - inbox stdin**, with the Project execution profile.
- The idle GUI was closed normally. The existing evaluator's application lock
  protected the saved gadget identity; the test reused pairing and opened no
  second simultaneous session. No pairing, installation or publishing occurred.
- The test controller created one temporary, conversation-bound inbox, installed
  the production Qt named-pipe listener, and submitted exactly one marked request
  using the production stdlib client. No Core.send shortcut or fake remote was used.
- The task required inspecting code, planning, adding `--text-file -`, preserving
  UTF-8/newlines and an optional BOM, bounding input to 60000 content bytes,
  rejecting invalid/oversized input safely, adding tests and usage notes, running
  tests, reviewing the diff and leaving a truthful handoff. Only three source/docs
  files and a trial report were allowed. External services, other devices,
  credentials, installs, commits, pushes and original-checkout writes were excluded.

The machine-readable [receipt](MB-38-atlas-dev-trial.json) retains the exact prompt
(local interpreter path replaced with `$HARNESS_ROOT`), messages, queue/run IDs,
all 18 tool-call records and both command jobs with their output and exit codes.
Secrets and provisioning data are absent. Detailed private runner files and its
incremental timeline are retained under `.local/atlas-dev-trial-20261116`.

## What actually happened

Times below are seconds from trial startup. UTC timestamps are in the JSON;
03:43-03:46 UTC on November 17 is November 16 in the owner's Chicago timezone.

| Time | Observation |
|---|---|
| 2.16 | Saved Muse session connected. |
| 2.39 | Pipe accepted the request: pending, duplicate false, delivery held. |
| 2.39 | Controller verified the chat was held and not enabled, then explicitly resumed only the trial queue. The external client did not resume it. |
| 6.35 | Remote run acknowledged. |
| 43.62 | The Muse agent began with bridge.context, then read the client, tests and guide. |
| 67.46 | The Muse agent saved its development plan. |
| 70-110 | Seven file.edit calls changed the client, tests and guide. |
| 121.06 | First command completed: 17 client tests passed, exit 0. |
| 146.87 | Second command completed: 110 related tests passed, exit 0. |
| 155.02 | The Muse agent reviewed its changes through change.review. |
| 169.97 | The Muse agent wrote its development report in the isolated project. |
| 172.39 | The Muse agent marked the plan complete. |
| 176.06 | Dedicated remote run finished. |
| 179.20 | Pipe status returned acknowledged; it returned no Muse reply text. |
| 179.24 | Trial queue held, test-owned work cleaned up, temporary inbox deleted/revoked, identity released. |

There were **18 tool calls, all succeeded**: bridge.context 1, file.read 4,
plan.update 2, file.edit 7, shell.run 2, change.review 1 and file.write 1.
There was one submitted request and one remote run. No uncertain-send replay,
follow-up prompting, tool failure or test failure was needed. Both test jobs
finished within shell.run's initial wait, so shell.job was not needed.

## Development result and independent review

The Muse agent changed `musebridge/inbox_client.py`, `tests/test_inbox_client.py` and
`RUNNING.md`. The client now accepts `submit --text-file -`, reads at most 60004
bytes from ordinary binary stdin (content limit plus optional BOM and overflow
sentinel), and rejects malformed or oversized text before calling the pipe.
Existing file input and status behavior are retained; no new dependency was added.
Seven new tests cover these behaviors. The Muse agent's own handoff is preserved as
`.local/atlas-dev-stdin-20261116/ATLAS-DEV-REPORT.md`.

Codex reviewed the diff and independently confirmed both job records, then:

- Ran an independently written behavioral oracle: **11/11 checks passed**,
  including CRLF preservation, multibyte size boundaries, a BOM at the boundary,
  invalid/incomplete UTF-8, bounded overflow reads, unchanged file input and status.
- Re-ran the combined related suites in the isolated checkout:
  **127 passed in 23.23 seconds**.
- Ran the actual CLI in separate processes against a real current-user Windows
  pipe in a temporary offline catalog: **5/5 scenarios passed**. Unicode/BOM/CRLF
  survived into the queue; duplicate keys preserved the original row; bad and
  oversized input produced safe failures; status and duplicates preserved the hold.
- Copied the reviewed three-file patch into the main checkout. Codex then improved
  the documentation example to set UTF-8 output in a scoped PowerShell block,
  use a quoted pipe variable and use a fresh idempotency key. The Muse agent's original
  example did not explicitly configure Windows PowerShell's output encoding.
- `git diff --check` passed.
- Full combined suite: the first run exposed a pre-existing timing-test error;
  the correction and final result are recorded below.

Exact independently repeated targeted command:

```powershell
& .venv/Scripts/python.exe -m pytest -q tests/test_inbox_client.py tests/test_local_inbox.py tests/test_local_inbox_pipe.py tests/test_request_queue.py tests/test_activation.py
```

The copyable-client import test also passes with both PySide6 and musebridge
blocked. The fallback for a Python stream without `.buffer` reads a bounded
number of characters before encoding; ordinary Windows piped stdin uses the
byte-bounded buffer path. A literal file named `-` now requires a path such as
`./-`, following the normal stdin convention.

## Additional MB-38 verification and restored state

The existing maximum-image GUI-thread test was run on this PC:
**39.487 ms** for the synchronous handler, a valid image of exactly
**2097152 encoded bytes / 40000000 decoded pixels**; **1 passed in 16.78s**.
This was the actual QApplication thread with a disposable catalog, not an image
decode-only estimate. It is one development-PC measurement, not a latency SLA.
The first invocation mistakenly selected this test from test_local_inbox.py;
pytest reported no matching test and ran none. The corrected invocation used
test_local_inbox_pipe.py and produced the measurement above.

MuseBridge was reopened on the secondary display using the saved pairing.
Native UI inspection showed Connected and the original prepared Notepad/voice
draft and owner-check window. The trial conversation and local code/report remain
available for review. Read-only inspection confirmed schema 6, all 18 successful
trial tool calls, and **zero remaining local inbox grants**. No test secret remains
authorized. No changes were committed or pushed by this trial.

The restarted GUI's Queue -> Local inbox entry was also inspected by eye and
native accessibility: the empty dialog opens, explains holds/restart, shows a
blank secret field, enables Create and disables secret/regenerate/enable/delete
actions until an inbox exists. The companion remained visible alongside it.
No grant was created during this UI review. The dialog was closed and the Chat
view and owner-check controls restored. This does not verify every populated
dialog state by eye; the grant lifecycle is covered by local integration tests.

Still open: populated inbox dialog states by eye, real microphone and Notepad action
acceptance, day-use acceptance and the other existing 1.0 gates. This one task
does not establish broad Muse agent coding reliability or physical desktop control.

## Final combined-suite result

The first full run returned **1 failed, 734 passed, 5 skipped in 345.76s**.
`test_slow_client_is_closed_at_five_seconds_without_reply` measured 3.8985637s
against a 4.5s lower bound. Its stopwatch began after `connect()` returned;
`connect()` pumps the shared Qt event loop, allowing other callbacks to consume
part of the already-running five-second server budget. The test therefore
incorrectly reported early expiry. This was not a Muse agent stdin failure.

Codex corrected the test to derive the start from the accepted connection's
stored monotonic deadline minus FRAME_TIMEOUT_MS. Production code, its five-second
timeout, the lower/upper bounds, and assertions for no reply, no queue row and
released capacity are unchanged. The pipe suite then passed **18/18 in 7.17s**.

A separate real-pipe reproduction deliberately inserted 1.25 seconds of unrelated
work after acceptance and before starting the old stopwatch. Closure occurred
**5.017s after server acceptance**, but the old stopwatch read **3.767s**. There
was no reply and no queued request. This confirms the measurement error rather
than merely assuming it from a passing retry.

The full rerun with this correction passed: **735 passed, 5 skipped, 0 failed
in 347.85 seconds**. The JUnit receipt is retained at
`.local/atlas-dev-trial-20261116/full-suite-final.xml`; its hash and skip reasons
are recorded in the JSON receipt. Command:

```powershell
& .venv/Scripts/python.exe -m pytest -q --junitxml=.local/atlas-dev-trial-20261116/full-suite-final.xml
```
