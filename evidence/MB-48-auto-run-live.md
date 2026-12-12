# MB-48 — background auto-run live chat

Date: 2026-11-20

The queue driver includes enabled queues but previously returned when `chat_ready` was false. In parallel mode readiness depends on `LiveChats` state, which is normally established when the UI opens a chat; an unopened auto-run conversation therefore could stay pending indefinitely.

The driver now requests `LiveChats.ensure` for enabled auto-run conversations with pending work, subject to the existing slot limit. It checks the auto-run decision before and after opening, preserves the normal delivery checks, and records a deduplicated waiting event on failure. The status CLI uses a read-only SQLite connection and reports saved preferences, queue counts, last acknowledged send and policy decision. Runtime queue holds are not persisted and cannot be inferred by the CLI.

Validation is limited by this execution environment: the specified live-checkout virtual environment was denied execution by the sandbox. A fallback Python with cached packages failed collection because its dependencies and vendored SDK were incomplete. Compilation and the isolated SQLite status check are recorded in the handoff; no real Muse connection or owner acceptance was attempted.
