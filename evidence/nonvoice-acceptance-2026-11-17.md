# Non-voice acceptance follow-up

November 17, 2026. Candidate 0.8.0 working tree.

## Notepad and Windows desktop

The prepared Notepad document and its Save As dialog still held the exact
fixture sentence. A single continuation sent to its dedicated Muse agent
conversation was acknowledged in 2.35 seconds. The Muse control stream reset
at 18.44 seconds. MuseBridge recorded the run as unknown. The run recorded no
desktop calls and the expected output file was absent at read-back. The
original draft was preserved. Reconcile the run before asking the Muse agent to perform
the same action again. [Owner walkthrough](../docs/OWNER-ACCEPTANCE-2026-11-16.md).

A separate, disposable Windows form on the secondary display exercised the
production reference-based desktop adapter. Native UI Automation exposed the
edit fields by automation ID. After the exact fixture held foreground, the
adapter set three fields and invoked Save. The form's saved JSON matched all
three expected values. This verifies native desktop adapter effects on that
fixture. The Muse agent-to-Notepad modal save remains open.

A second independent fixture used the native Windows Save As dialog. Snapshot
and UI Automation identified an owned modal. The focus action returned and the
filename action was refused because the dialog was outside the foreground.
No file was saved.
This exercises the exact-target foreground refusal with a real modal.

## Teach and companion

In a separate read-only Muse agent turn, the Muse agent reported version **1** from its
saved VM skill file. The local owner-confirmation preference also reads
version 1. The bundled Teach preview offers version 2. Live install and
read-back of v2 and owner confirmation remain open. The read-only trial
receipt is under `.local/nonvoice-skill-readback-20261117/`.

A separate native companion probe passed on the secondary display. It
verified quiet transparent idle, hover controls, quick Main draft projection,
independent side drafts, video playback, reduced motion, minimize behavior
and fixture cleanup. Ordinary-use observations still require the owner's
experience over time. Voice was outside this run.

The focused integration suite passed **31 tests**. It exercised the Teach
dialog, owner-check preparation, desktop modal guards and the Muse agent's compact
composer. The JUnit record is `.local/nonvoice-acceptance-targeted.xml`.

Raw transition and fixture receipts are under
`.local/nonvoice-acceptance-20261117/`.
