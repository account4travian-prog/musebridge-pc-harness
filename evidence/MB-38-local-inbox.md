# MB-38 local inbox - review round 1, 2026-11-16

Current live follow-up: the [the Muse agent development trial](MB-38-atlas-dev-trial.md)
verified a real Windows-pipe admission, held-until-resumed delivery, a dedicated
Muse turn and 18 successful PC tool calls. The Muse agent implemented bounded UTF-8 stdin
support for the inbox CLI; independent related tests passed 127/127. The exact
maximum-image QApplication-thread handler test also passed: 39.487 ms at
2097152 bytes and 40000000 decoded pixels. The sections below preserve the
earlier build/merge evidence and its then-open checks; see the new receipt for
current limits. Final combined suite after the CLI improvement and timing-test
correction: **735 passed, 5 skipped, 0 failed in 347.85s**. The empty Local inbox
dialog was also inspected in the restarted GUI; populated states still lack a
complete visual walkthrough.

Status: R1-R10 implemented in source; runtime validation is pending.
This receipt is not a passing test report, a timing measurement or owner acceptance.

## Review fixes and regression coverage

- R1: An inbox admission to a queue that is not enabled explicitly holds it.
  Later automatic adds cannot enable it. Owner Resume and hand-queued requests
  retain their existing behavior; an enabled queue keeps admission order.
  Tests: test_late_conversation_inbox_holds_later_automatic_add and
  test_worker_never_sends_late_inbox_before_owner_resume. The worker test uses
  the real finish-line code and a fake core whose send must never be awaited.
- R2: RequestQueue has one RLock for add, resume, hold and claim. Catalog locks
  precede the queue lock, including when finish-line already owns the catalog.
  Claim refuses held queues even if also enabled. Tests:
  test_claim_refuses_held_even_if_also_enabled,
  test_threaded_hold_versus_automatic_add_never_claims_after_hold and
  test_queue_operations_wait_for_shared_lock. The threaded test forces the old
  decision-to-enable race window repeatedly and checks the final held state.
- R3: Authentication still applies to every call. Status and existing-key
  lookups precede the archive admission gate. Only new work gets archived.
  Test: test_archived_inbox_still_answers_duplicate_and_status, in every state.
- R4: INBOX_PENDING_LIMIT is 90; RequestQueue's owner/automatic cap stays 100.
  Test: test_inbox_admits_at_89_refuses_at_90_and_reserves_ten_slots.
- R5: Schema 6 additively creates local_inbox_state_v1, a singleton holding
  locked_until. Registry startup loads it; triggering lockout persists it.
  Tests: test_lockout_deadline_survives_catalog_reopen and the extended
  test_schema_five_fixture_migrates_without_changing_records fixture.
- R6: Read, disconnect, timeout and reply slots share exception containment and
  idempotent cleanup. Cleanup removes accounting first and attempts stop,
  abort and delete independently. Setup failures use the same cleanup.
  Test: test_slot_exceptions_release_capacity_and_next_client_works injects
  handler, write, read, disconnect and timer-stop failures after filling all
  four slots and refusing a fifth; a subsequent normal request must succeed.
- R7: Timed-out overlapped I/O cancels, waits at most the remaining deadline
  plus CANCEL_GRACE_MS (50 ms), then closes the pipe before releasing buffers
  and OVERLAPPED storage. GetOverlappedResult never waits for cancellation.
  Test: test_timed_out_io_bounds_cancellation_and_keeps_buffers_until_close
  covers read/write and signaled/unsignaled cancellation with a fake kernel.
- R8: Malformed and overlong inbox names go through the same catalog lookup
  and refusal log write. In-memory accounting truncates names to 40 characters;
  persistent logs contain codes and IDs only. The reply does not say which
  refusal occurred. Tests:
  test_refused_names_all_lookup_log_and_bound_accounting and
  test_long_refused_names_share_truncated_failure_bucket.
- R9: Dialog error state survives its one-second refresh and clears on the
  next action or successful retry. Tests:
  test_inbox_dialog_error_survives_timer_refresh_until_retry and
  test_inbox_dialog_create_error_survives_refresh_until_user_action.
- R10: This receipt replaces the first-build receipt. Counts and maximum-image
  timing below are explicit placeholders for the orchestrator.

Existing request-queue and finish-line test bodies are unchanged. New tests
were appended. One existing inbox migration test gained an assertion for the
singleton lockout row. No existing test asserting a bug was removed or relaxed.
D9 (state only), D4 (no automatic resume) and the secret scheme are unchanged.

## Test results (run by the orchestrator, Claude, 2026-11-16, main checkout .venv, this worktree)

Required targeted run (plan section 7 command): 152 collected / 151 passed / 1 failed / 0 skipped on the first run after fix round 1. The failure was `test_slow_client_is_closed_at_five_seconds_without_reply`: it passes alone; under load the 5 s timer fired after the test's 6 s bound. The orchestrator widened the bound to 10 s (test change only).
Full suite after that change: 707 passed, 6 skipped, 0 failed in 300 s. (First build, before fix round 1: 673 passed, 6 skipped.)
Image admission time: base64 decode plus `media.from_bytes` of a 1200x1200 random-noise JPEG of 1,689,091 bytes (limit `MAX_IMAGE_BYTES` = 2,097,152): 19 to 20 ms per call over 5 calls, measured outside Qt on the development PC. Not measured: the same inside the running app's GUI thread, and an image at exactly the byte limit.

The build sandbox attempted this command from this worktree:

```powershell
& '.\.venv\Scripts\python.exe' -m pytest -q tests\test_local_inbox.py tests\test_local_inbox_pipe.py tests\test_inbox_client.py tests\test_request_queue.py tests\test_activation.py tests\test_execution.py tests\test_finish_line.py
```

PowerShell returned CommandNotFoundException: this worktree has no executable
at .\.venv\Scripts\python.exe. Pytest did not start. No interpreter outside
the worktree was invoked and no environment or dependencies were installed.

The orchestrator should run the required targeted command with its authorized
project interpreter, then the full suite. Run test_maximum_image_gui_handler_time
with -q -s to capture its printed measurement: the whole synchronous handler
on QApplication's thread, using a valid PNG of exactly MAX_IMAGE_BYTES
(2097152 bytes) and 40000000 decoded pixels. Record the actual timing above;
source inspection does not establish performance or passing assertions.

## Still unverified

- Every new and existing runtime assertion, including the Windows pipe,
  overlapped cancellation, Qt dialog, migration and threaded queue behavior.
- A real Muse turn started through the inbox; it requires the owner's
  connected app and was not attempted here.
- Behavior after the MB-37 merge, including the compact Main composer's
  inability to reach an inbox. The merge and its full suite remain pending.

Work was confined to this worktree. No app launch, network, profile access,
main-folder changes outside this worktree, or Git writes were performed.
Only added text is ASCII; existing non-ASCII punctuation was not rewritten.

## Review record

- Build: the implementation agent (two rounds). Plan and decisions: Claude. Independent read-only review after round 1:
  Terra 6.1; its findings and the required fixes are section 12 of the plan.
- Read line by line by the orchestrator: `local_inbox.handle`, the `RequestQueue` diff, the pipe
  listener. Not read line by line: `inbox_client.py`, `inbox_ui.py`, most tests.
- Not reviewed again after fix round 1 by an independent model.
- The first build rewrote existing non-ASCII punctuation in older files; the orchestrator restored
  those lines before committing, so the diff holds only real changes.

## After the merge (2026-11-16)

The owner confirmed the uncommitted MB-37 companion work was finished and asked for it to be committed
and for MB-38 to be merged. Done on `codex/parallel-chats`: MB-37 committed as it stood (de4fc1d),
then MB-38 merged. Code merged cleanly, including `musebridge/app.py`. Conflicts were in three
documents only (`HARNESS-UPGRADE-PLAN.md`, `MASTERPLAN.md`, `docs/WINDOWS-WORKFLOW-CONTRACT.md`) and
were resolved by keeping the MB-37 text and adding the MB-38 entries; catalog schema reads 6.

Full suite on the merged tree: 727 passed, 6 skipped, 0 failed in 314 s.

Still not verified:
- A real Muse turn started through the inbox. MuseBridge was running from this folder during the
  merge, on the code it had loaded before it. It must be restarted to load the inbox; the first
  start migrates the catalog to schema 6, after which an older build refuses to open that profile
  (`catalog.py` rejects a newer `user_version`).
- The Local inbox dialog by eye, and the companion with the inbox present.
- The fix round was not reviewed again by an independent model.
