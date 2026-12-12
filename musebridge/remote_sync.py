"""Sync Android/mobile side-chats and remote history over the Muse Gadget link."""
from __future__ import annotations

import base64
import json
import time
import uuid
from urllib.parse import quote

from musegadget.noise import Header

MAX_VM_FILE_BYTES = 8 * 1024 * 1024
REMOTE_SOURCES_PREF = 'remote_chat_sources'
SIDE_CHAT_MANIFEST_PATH = 'workspace/musebridge/side_chats.json'


def remote_sources(catalog) -> dict[str, str]:
    """Return mapping of conversation IDs to external source labels (e.g. 'android')."""
    raw = catalog.preference(REMOTE_SOURCES_PREF, default={})
    return dict(raw) if isinstance(raw, dict) else {}


def is_remote_conversation(catalog, cid: str) -> bool:
    """Return True if cid was linked/imported from an external Muse client."""
    return cid in remote_sources(catalog)


def attach_remote_conversation(catalog, session_id: str, title: str | None = None,
                               project_id: str | None = None, *, source: str = 'android') -> dict:
    """Link an existing remote Muse session_id into the local catalog without duplicating it."""
    if not isinstance(session_id, str):
        raise ValueError('Session ID must be text')
    cleaned_id = session_id.strip()
    if not cleaned_id or len(cleaned_id) > 128 or any(ch.isspace() for ch in cleaned_id):
        raise ValueError('Enter a valid side-chat session_id (1..128 non-space characters)')
    cleaned_title = title.strip()[:200] if isinstance(title, str) and title.strip() else None
    if project_id:
        catalog.project(project_id)

    existing = catalog.rows('SELECT * FROM conversations WHERE remote_id=? LIMIT 1', (cleaned_id,))
    if existing:
        row = existing[0]
        if row['archived']:
            catalog.archive_conversation(row['id'], False)
        if cleaned_title and row['id'] != 'main' and row['title'] != cleaned_title:
            catalog.rename_conversation(row['id'], cleaned_title)
        if project_id and not row['project_id']:
            with catalog.lock, catalog.db:
                catalog.db.execute('UPDATE conversations SET project_id=? WHERE id=?', (project_id, row['id']))
        sources = remote_sources(catalog)
        if row['id'] not in sources:
            sources[row['id']] = source
            catalog.preference(REMOTE_SOURCES_PREF, sources)
        return {**catalog.conversation(row['id']), 'created': False}

    cid = cleaned_id
    if catalog.rows('SELECT 1 FROM conversations WHERE id=?', (cid,)):
        cid = str(uuid.uuid4())
    label = cleaned_title or f'Android chat · {cleaned_id[:8]}'
    with catalog.lock, catalog.db:
        catalog.db.execute(
            'INSERT INTO conversations(id,project_id,title,remote_id,created) VALUES(?,?,?,?,?)',
            (cid, project_id, label, cleaned_id, time.time()),
        )
    sources = remote_sources(catalog)
    sources[cid] = source
    catalog.preference(REMOTE_SOURCES_PREF, sources)
    catalog.event(cid, 'remote_chat.linked', {'session_id': cleaned_id, 'source': source})
    return {**catalog.conversation(cid), 'created': True}


async def read_vm_file(session, path: str, *, max_bytes: int = MAX_VM_FILE_BYTES,
                       chunk_size: int = 65536) -> bytes:
    """Read a home-relative file from the paired Muse VM via POST /fs/read."""
    if not isinstance(path, str) or not path.strip():
        raise ValueError('VM file path is required')
    clean_path = path.strip().lstrip('/')
    buffer = bytearray()
    offset = 0
    headers = [Header('Content-Type', 'application/json')]
    while True:
        body = json.dumps({'path': clean_path, 'offset': offset, 'len': chunk_size}).encode('utf-8')
        reply = await session.request('POST', '/fs/read', body, headers=headers)
        if reply.get('status') == 404:
            raise FileNotFoundError(f'VM file not found: {clean_path}')
        if not reply.get('ok'):
            raise RuntimeError(f"VM file read failed (HTTP {reply.get('status')}) for {clean_path}")
        payload = reply.get('response')
        if isinstance(payload, dict) and 'result' in payload and isinstance(payload['result'], dict):
            payload = payload['result']
        if not isinstance(payload, dict):
            raise ValueError(f'Unexpected /fs/read payload for {clean_path}')
        if isinstance(payload.get('data_base64'), str):
            chunk = base64.b64decode(payload['data_base64'])
        elif isinstance(payload.get('text'), str):
            chunk = payload['text'].encode('utf-8')
        else:
            chunk = b''
        if len(buffer) + len(chunk) > max_bytes:
            raise ValueError(f'VM file exceeds maximum size ({max_bytes} bytes): {clean_path}')
        buffer.extend(chunk)
        offset += len(chunk)
        if payload.get('eof', True) or not chunk:
            break
    return bytes(buffer)


def _extract_messages(response) -> list[dict]:
    if isinstance(response, list):
        return [item for item in response if isinstance(item, dict)]
    if isinstance(response, dict):
        result = response.get('result')
        if isinstance(result, list):
            return [item for item in result if isinstance(item, dict)]
        if isinstance(result, dict):
            for key in ('messages', 'items', 'history'):
                if isinstance(result.get(key), list):
                    return [item for item in result[key] if isinstance(item, dict)]
        for key in ('messages', 'items', 'history'):
            if isinstance(response.get(key), list):
                return [item for item in response[key] if isinstance(item, dict)]
    return []


async def sync_chat_history(session, catalog, cid: str, *, limit: int = 20) -> int:
    """Pull recent messages for a linked chat via GET /chat/history and project missing ones."""
    row = catalog.conversation(cid)
    remote_id = row.get('remote_id')
    path = f'/chat/history?limit={int(limit)}'
    if remote_id:
        path += f'&session_id={quote(str(remote_id), safe="")}'
    reply = await session.request('GET', path)
    if not reply.get('ok'):
        if reply.get('status') == 404:
            return 0
        raise RuntimeError(f"Chat history request failed (HTTP {reply.get('status')})")
    entries = _extract_messages(reply.get('response'))
    existing_ids = {m['id'] for m in catalog.messages(cid)}
    imported = 0
    for idx, entry in enumerate(entries):
        msg_id = entry.get('message_id') or entry.get('id') or f'remote-{idx}'
        raw_role = str(entry.get('role') or '').lower()
        role = 'You' if raw_role in ('user', 'human', 'caller') else 'Muse'
        text = entry.get('display_text') or entry.get('content') or entry.get('text') or ''
        if not isinstance(text, str) or not text:
            continue
        if len(text.encode('utf-8')) > 65536:
            text = text[:16000] + '\n…[truncated]'
        if msg_id not in existing_ids:
            imported += 1
        catalog.message(cid, str(msg_id), role, text)
    return imported


async def discover_remote_chats(session, catalog) -> list[dict]:
    """Discover externally created side-chats from the VM manifest file if present."""
    try:
        raw = await read_vm_file(session, SIDE_CHAT_MANIFEST_PATH, max_bytes=256 * 1024)
    except FileNotFoundError:
        return []
    try:
        data = json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f'Invalid JSON in {SIDE_CHAT_MANIFEST_PATH}: {exc}') from exc
    items = data.get('chats', []) if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError(f'{SIDE_CHAT_MANIFEST_PATH} must contain a list or {{"chats": [...]}}')
    attached = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        session_id = entry.get('session_id') or entry.get('id')
        if not isinstance(session_id, str) or not session_id.strip():
            continue
        title = entry.get('title') or entry.get('name')
        attached.append(attach_remote_conversation(catalog, session_id, title=title))
    return attached


def side_chat_sync_prompt() -> str:
    """Return a copyable prompt asking Atlas to export active side-chat IDs for MuseBridge."""
    return (
        'Please write a JSON list of my active Muse side-chats (from the mobile/web app) '
        f'to `~/{SIDE_CHAT_MANIFEST_PATH}` in the format '
        '`{"chats": [{"session_id": "...", "title": "..."}]}` so MuseBridge can display '
        'and attach them on my PC.'
    )
