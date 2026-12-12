# Sanitization log

This repository is a public copy of a private working tree, reviewed before
publication. This file records the classes of change made, not the values
removed.

## Included

- Application source (`musebridge/`), tests (`tests/`), development tools
  and the evaluation suite (`tools/`), ESP32 provisioning firmware
  (`firmware/serial-ble/`, build outputs excluded), design documents
  (`docs/`, plus the root planning documents), dated acceptance receipts
  (`evidence/`), dependency lockfile, and the board photograph.

## Excluded entirely

- The upstream Muse Gadget SDK checkout (`vendor/muse-gadget-sdk/`): a
  large separate project under its own license that also contains a device
  signing key. `vendor/PINNED.md` records the exact upstream revision to
  fetch.
- Local runtime state (`.local/`), the owner's PC workspace folder,
  virtual environments, test caches, firmware build outputs (`.pio/`).

## Replaced with generic terms

- The owner's name (kept only in the LICENSE copyright line) and the names
  of the owner's AI assistants and internal model seats, replaced in prose
  with role descriptions ("the owner", "the Muse agent", "the
  implementation agent", "a helper model"). Development-history documents
  are otherwise preserved as written, including dates and work-item codes.
- Personal account addresses, the home network name, private IP addresses
  and the paired device's identifier suffix.
- Local absolute paths in test fixtures (a fictional example user).
- Conversation and run identifiers in evidence tables and in one probe
  script, replaced with placeholders.
- A synthetic form-fixture name in the evaluation tasks.

## Checks run before publication

- Automated secret scanning (gitleaks) over the full tree: no findings.
- Denylist greps for names, addresses, device and account identifiers and
  internal terms: no hits outside the LICENSE.
- The board photograph was re-encoded to strip EXIF metadata (the original
  carried a phone model and timestamp).
- Python sources byte-compile clean after edits.

Fixture strings inside tests (for example a value that looks like a token,
used to verify redaction) are synthetic test data, reviewed individually.

## Update, 2026-11-16

The tree was refreshed from the private working tree at candidate 0.8.0,
including the floating companion work (MB-36/MB-37) that had not yet been
committed anywhere. The same exclusions and replacements as the original
publication were applied: the upstream SDK checkout stays out, build and
session folders stay out, personal and device identifiers were replaced
with generic terms, and the board photograph was re-encoded from the
original camera file to strip its EXIF (phone model and timestamp; no
GPS data was present). Secret scanning (gitleaks) and the denylist greps
were re-run over the refreshed tree before publication: no findings
outside the LICENSE copyright line.

## Update, 2026-12-11

The tree was refreshed again from the private working tree (HEAD
c848a84b plus uncommitted work: the `atlas` CLI and the persistent
visual-grants change). Same exclusions and replacements as before, with
three additions this round: two short PC audio recordings in
`audio-capture/` were left out (binary audio cannot be sanitized; their
log sidecars are included, so the record remains); a test fixture that
carried the owner's real LAN address was rewritten to a TEST-NET-1
address (192.0.2.5) with the assertion unchanged; and per-device instance
GUIDs in a device enumeration listing were replaced with a placeholder
(the class GUIDs in it are public constants and stay). Identifiers inside
a trial-evidence JSON file were replaced with consistent placeholders
that preserve the file's referential structure. Secret scanning
(gitleaks), the denylist greps and a byte scan for credential values from
the private tree's configuration were re-run over the refreshed tree
before publication: no findings outside the LICENSE copyright line. An
independent checker audited the refreshed tree against the raw source;
its one finding (the owner's first name surviving inside a link anchor)
was fixed before publication.

## 2026-12-11 (later) — CLI renamed in the public tree

At the owner's direction, the command-line client is not published under his
agent's name. In this public tree only: `musebridge/atlas_cli.py` →
`musebridge/musebridge_cli.py`, `atlas_ipc.py` → `musebridge_ipc.py`,
`atlas_protocol.py` → `musebridge_protocol.py`; the command is `musebridge`
(argparse prog, docs, examples); its environment variables are
`MUSEBRIDGE_CONVERSATION_ID` / `MUSEBRIDGE_CLI_ENDPOINT`, its config file is
`musebridge-cli.json`, and its IPC server name prefix is `MuseBridge-cli-`.
The owner's own build keeps the original names; the rename is a publication
transform, applied consistently so the published tree is self-contained.

## 2026-12-11 (night) — business material removed; history rewritten

An exposure audit (owner-ordered, two workers + an independent checker,
verdict NOT FIT) found business material belonging to the owner's private
business software in the 2026-12-11 refresh that the credential/identifier
sanitize had never covered: a real identification-trial record from that
software, the local-inbox design doc's strategy passages for it, its
internal page names and local service URL in the page-panel code and its
tests, and an internal master-plan path in the upgrade plan. The owner ordered it out. The Dec 11 commits were
rewritten from the last clean November commit with that material removed or
genericised and force-pushed; the November history is untouched. Verified
after the rewrite: no pricing, promo, discount, cost, revenue, buyer,
customer, order, or store-name data has ever appeared in any commit, and the
removed items no longer appear in any commit.
