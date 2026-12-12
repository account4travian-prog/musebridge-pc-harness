# MB-37c Notepad Save As guard correction - 2026-11-17

Status: modal binding and asynchronous focus corrections implemented. Desktop
acceptance remains incomplete: the output file was not created, and the live
controller stopped at the prescribed retry limit after activity/foreground
refusals. No guard was bypassed and no file/shell tool wrote the result.

## Owner report and reproduced diagnosis

The owner supplied Muse's actual dedicated-chat report: the exact sentence was typed
into the prepared Notepad document, but every action inside Save As refused with
`target is not foreground; request an explicit focus action first`. `set_text`
on the Document control had also correctly refused; `type` then entered the text.
Those two action types remain distinct.

Production `desktop.windows` and `desktop.snapshot` calls independently found:

- The original prepared Notepad window was visible and disabled by its dialog.
- Its UIA subtree contained an enabled Save As window and File name Edit/Save
  Button controls. The document still contained exactly the requested 39-character
  sentence, `MuseBridge desktop acceptance 44b39f66.`
- Win32 GA_ROOT for those dialog controls was the Save As HWND, and GW_OWNER for
  that HWND was the prepared Notepad HWND. Both belonged to the Notepad process.
- The production mutation guard compared foreground with the caller's original
  Notepad HWND even when the selected UIA control belonged to Save As. Focusing
  the dialog could never satisfy that parent-window equality check.

The read-only diagnosis did not modify the unsaved document or its dialog.
Detailed private snapshots are under `.local/notepad-modal-check-20261117`.

## Correction

`desktop.py` now derives the native action window from the selected control (or a
bounded UIA ancestor walk for virtual controls). It accepts the original window
or a same-process native window whose bounded Win32 owner chain reaches that
original window. An unrelated window sharing a process is insufficient; foreign
processes, cycles and unresolvable windows are refused.

Legacy actions and v2 reference actions both compare foreground with that exact
native action window. Ownership and process identity are rechecked immediately
before effects, including mouse fallback and key input. Coordinate actions keep
their original window binding: foregrounding a dialog does not authorize clicking
coordinates on its disabled owner. Idle, session, integrity, foreground-change,
fullscreen-focus and execution-policy checks remain in place.

The first corrected live focus call exposed an additional timing issue: UIA's
SetFocus returned before Windows activated the dialog. The immediate verification
reported failure; a fresh read then confirmed the dialog was foreground. This was
reconciled before any filename input. Focus verification now observes that one
requested effect for up to one second, with cancellation/policy and ownership
checks; it never repeats input or forces activation. Failure remains an error.

The [structured receipt](MB-37c-notepad-modal-guard.json) records source hashes,
native relationship findings, both live outcomes, test results and reload state.

## Validation and live boundary

- First focused run: 62 passed, 1 failed. A new test expected the narrow
  DesktopActionRefused subclass for a locked desktop, but the existing dispatch
  rejects it earlier with ValueError. The assertion was corrected to the existing
  refusal contract; production lock behavior was not changed.
- Modal binding plus mouse-fallback coverage: **64 passed**.
- Final focused desktop/refs/launch/modal coverage, including delayed and failed
  focus activation: **66 passed in 11.50s**.
- Intermediate full suite, started before the asynchronous-focus follow-up:
  **751 passed, 5 skipped in 363.01s**. Its scope is the earlier source/test state,
  not final combined validation. A final full rerun is recorded below.
- `git diff --check` passes.

The controlled live attempt used actual `desktop.snapshot` and `desktop.act` in
the production adapter, not a remote Muse turn, mocked UI or alternate input API.
It confirmed the existing document and modal, successfully focused Save As, then
received a recent-activity refusal on filename set_text. After waiting 3.1 seconds,
its only retry was refused because another window was foreground. Read-only
inspection identified Firefox as foreground, so this was a legitimate refusal
under the corrected exact-target guard. The controller stopped. The initial focus
failure and subsequent guarded attempt are both retained in private JSON receipts.

No filename or document text was changed by these attempts; no Save invocation
occurred. Independent read-only inspection found no `notepad-acceptance.txt`.
No physical/voice owner-acceptance checkbox was certified.

## Reload and next owner action

The idle harness was closed normally after verifying zero sending outbox/queue
rows and zero active runs. It was restarted on the secondary screen with the
existing pairing and corrected source. The restart deliberately omitted
`--owner-checks`, because that flag reopens the prepared input file and stages the
original typing prompt; the existing unsaved Notepad and Save As dialog were kept.

A continuation prompt is staged, **not sent**, in **Notepad and voice acceptance**.
It asks Muse to finish the existing Save As through the desktop tools, wait after
explicit focus, use the exact output path, honor the one-retry limit and read the
result independently. When ready, Send that draft, foreground the existing
Notepad/Save As dialog and keep the PC idle until Muse finishes. Keep other apps
from taking foreground. The saved-file result and owner observation remain open.

## Final combined validation

**753 passed, 5 skipped, 0 failed in 350.60s**, on the final combined source.
The five skips concern Windows symlink privileges. Command:

```powershell
.venv/Scripts/python.exe -m pytest -q --junitxml=.local/notepad-modal-check-20261117/full-suite-final.xml
```

The XML hash and skipped test names are in the structured receipt. Final read-only
inspection confirmed one prepared Notepad window, the exact unsaved sentence,
the still-open Save As dialog and no result file. Native harness inspection
confirmed Connected and the unsent continuation draft.

Earlier MB-37/MB-38 trial receipts retain their original scope. This correction
does not alter the 1.0 desktop, voice or day-use acceptance gates.
