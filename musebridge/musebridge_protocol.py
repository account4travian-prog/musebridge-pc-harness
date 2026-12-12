"""Atlas CLI protocol core for MuseBridge (Qt-free, stdlib only).

A local agent on the PC (for example a Claude Code / Opus session working in
ProjectRelay) asks the *running* MuseBridge app to send a request to Muse
(Atlas) in a dedicated MuseBridge conversation, through the harness's own
request queue. This module holds the wire format and validation so both the
IPC server inside MuseBridge and the CLI can share one definition, and so the
logic can be tested without Qt or the gadget SDK.

Wire format: one UTF-8 JSON object per connection, newline terminated,
at most MAX_REQUEST_BYTES. One JSON response object, newline terminated.

Request:
    {"op": "call", "conversation_id": "<id>", "text": "<task>",
     "request_id": "<caller-generated id, for idempotent retries>"}

Response:
    {"ok": true, "queue_id": "<id>", "state": "pending"}
    {"ok": false, "error": "<plain reason>"}

Rules carried from the harness itself:
- 'main' is never accepted (RequestQueue.add refuses it: main-chat completion
  is shared with phone/web, so a caller could not tell its reply from another).
- The conversation must already exist and not be archived. The CLI never
  creates conversations; the owner creates the dedicated conversation in
  MuseBridge, which is also where its project and profile are pinned.
- Text is capped at 64 KiB, matching Core.send / RequestQueue limits.
- request_id is the idempotency key: RequestQueue.add(automatic_request=...)
  returns the existing queue row for a repeated request_id, so a caller that
  retries after a dropped connection never sends the task twice.
"""
from __future__ import annotations

import json
import re

MAX_REQUEST_BYTES = 68 * 1024
MAX_TEXT_BYTES = 64 * 1024
_REQUEST_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{7,63}$")
_CONVERSATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class ProtocolError(ValueError):
    pass


def parse_request(raw: bytes) -> dict:
    if not isinstance(raw, (bytes, bytearray)):
        raise ProtocolError("request must be bytes")
    if len(raw) > MAX_REQUEST_BYTES:
        raise ProtocolError("request too large")
    try:
        data = json.loads(bytes(raw).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ProtocolError("request is not valid UTF-8 JSON") from None
    if not isinstance(data, dict):
        raise ProtocolError("request must be a JSON object")
    if data.get("op") != "call":
        raise ProtocolError("unsupported op")
    cid = data.get("conversation_id")
    if not isinstance(cid, str) or not _CONVERSATION_ID.match(cid):
        raise ProtocolError("conversation_id is missing or malformed")
    if cid == "main":
        raise ProtocolError("use a dedicated conversation, not main")
    text = data.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ProtocolError("text is empty")
    if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
        raise ProtocolError("text too large")
    request_id = data.get("request_id")
    if not isinstance(request_id, str) or not _REQUEST_ID.match(request_id):
        raise ProtocolError("request_id is missing or malformed")
    return {"op": "call", "conversation_id": cid, "text": text,
            "request_id": request_id}


def handle_request(raw: bytes, *, catalog, queue) -> dict:
    """Validate and admit one request. `catalog`/`queue` are the running
    app's own objects (musebridge.catalog.Catalog and
    musebridge.request_queue.RequestQueue), so admission goes through exactly
    the same checks and queue-enable path as the in-app queue UI."""
    try:
        req = parse_request(raw)
        conversation = catalog.conversation(req["conversation_id"])
        if conversation.get("archived"):
            raise ProtocolError("conversation is archived")
        queue_id = queue.add(req["conversation_id"], req["text"],
                             automatic_request=req["request_id"])
        return {"ok": True, "queue_id": queue_id, "state": "pending"}
    except (ProtocolError, ValueError, KeyError) as exc:
        return {"ok": False, "error": str(exc)[:300]}


def encode_response(response: dict) -> bytes:
    return (json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8")


def server_name(directory) -> str:
    """QLocalServer name for the MuseBridge CLI IPC endpoint of one MuseBridge
    profile. Mirrors musebridge.activation._server_name so the two local
    endpoints can never collide and profiles stay separate."""
    import hashlib
    import os
    from pathlib import Path

    profile = Path(directory).expanduser().resolve(strict=False)
    identity = os.path.normcase(str(profile)).casefold().encode("utf-8")
    return "MuseBridge-cli-" + hashlib.sha256(identity).hexdigest()
