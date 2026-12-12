"""Sync Atlas's current personal avatar and animations from the paired Muse VM."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import time

from PySide6.QtGui import QImage

from .remote_sync import read_vm_file

AVATAR_PREFIX = '/api/gadget/identity/avatar?'
VM_AVATAR_MANIFEST = 'workspace/avatars/manifest.json'
MAX_AVATAR_BYTES = 8 * 1024 * 1024

CLIP_MAP = {
    'idle': 'idle',
    'waking': 'waking',
    'working': 'working',
    'making_something': 'making-something',
    'milestone_level_up': 'milestone',
}


def valid_avatar_url(url: str | None) -> bool:
    """Verify an identity avatar URL matches the allowlisted Gadget API prefix."""
    if not isinstance(url, str) or not url.startswith(AVATAR_PREFIX) or len(url) >= 512:
        return False
    return not any(ord(ch) <= 32 or ord(ch) >= 127 or ch in '"\\#' for ch in url)


def _with_webp_rendition(url: str, renditions: dict | None, target_edge: int = 512) -> str:
    if not isinstance(renditions, dict):
        return url
    formats = renditions.get('formats') or []
    sizes = renditions.get('sizes') or []
    if not isinstance(formats, list) or 'webp' not in formats or not isinstance(sizes, list):
        return url
    valid_sizes = sorted(int(s) for s in sizes if isinstance(s, (int, float)) and 64 <= s <= 2048)
    if not valid_sizes:
        return url
    chosen = next((s for s in valid_sizes if s >= target_edge), valid_sizes[-1])
    candidate = f'{url}&size={chosen}&format=webp'
    return candidate if len(candidate) < 512 else url


async def _fetch_gadget_bytes(session, path: str, *, max_bytes: int = MAX_AVATAR_BYTES) -> bytes:
    """Fetch binary data from the VM's Gadget API service over the Noise session."""
    if hasattr(session, 'fetch_gadget_bytes'):
        return await session.fetch_gadget_bytes(path, max_bytes=max_bytes)

    from musegadget.link_client import HttpStream, REQUEST_TIMEOUT_S

    if not getattr(session, '_running', False):
        raise ConnectionError('Muse session is not connected')
    stream = HttpStream(max_bytes)
    stream_id = None

    def encrypt():
        nonlocal stream_id
        encrypted = session._transport.encrypt_http_request(
            'GET', path, b'', service='gadget', headers=session._http_headers(),
        )
        stream_id = encrypted.stream_id
        session._streams[stream_id] = stream
        return encrypted

    data = bytearray()
    try:
        await session._send_complete(encrypt)
        await asyncio.wait_for(stream.ready, REQUEST_TIMEOUT_S)
        if not 200 <= stream.status < 300:
            raise RuntimeError(f'Gadget asset fetch failed (HTTP {stream.status})')
        async for chunk in stream:
            if len(data) + len(chunk) > max_bytes:
                raise ValueError('Avatar asset exceeds maximum size limit')
            data.extend(chunk)
    finally:
        if stream_id is not None:
            session._streams.pop(stream_id, None)
            if not stream.ended and not stream.reset_requested:
                stream.reset_requested = True
                try:
                    await session._send_complete(
                        lambda: session._transport.encrypt_reset(stream_id, service='gadget', reason='consumer closed'),
                    )
                except Exception:
                    pass
        stream.close()
    return bytes(data)


def _write_atomic(dest: Path, payload: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + '.tmp')
    tmp.write_bytes(payload)
    os.replace(tmp, dest)


def _validate_image_bytes(payload: bytes, label: str) -> None:
    image = QImage.fromData(payload)
    if image.isNull():
        raise ValueError(f'Synced avatar {label} is not a valid image')


async def _sync_from_gadget_identity(session, synced_dir: Path) -> dict | None:
    reply = await session.request('GET', '/api/gadget/identity', service='gadget')
    if not reply.get('ok'):
        return None
    body = reply.get('response')
    if not isinstance(body, dict) or not body.get('ok'):
        return None
    result = body.get('result')
    if not isinstance(result, dict):
        return None
    avatar = result.get('avatar')
    if not isinstance(avatar, dict):
        return None
    image_map = avatar.get('image')
    if not isinstance(image_map, dict):
        return None

    renditions = avatar.get('still_renditions')
    saved_files = []
    manifest = {
        'source': 'gadget_identity',
        'updated_ms': result.get('updated_ms'),
        'synced_at': int(time.time()),
        'stills': {},
        'animations': {},
        'animations_darkmode': {},
    }

    for mode, filename in (('light', 'atlas-still.webp'), ('dark', 'atlas-still-darkmode.webp')):
        url = image_map.get(mode)
        if not valid_avatar_url(url):
            continue
        fetch_url = _with_webp_rendition(url, renditions)
        raw = await _fetch_gadget_bytes(session, fetch_url)
        _validate_image_bytes(raw, mode)
        target = synced_dir / 'stills' / filename
        _write_atomic(target, raw)
        manifest['stills'][mode] = str(target.relative_to(synced_dir))
        saved_files.append(filename)

    variants = avatar.get('video_variants')
    if isinstance(variants, dict):
        for remote_key, local_state in CLIP_MAP.items():
            entry = variants.get(remote_key)
            if not isinstance(entry, dict):
                continue
            for mode, folder, suffix in (
                ('light', 'animations', f'atlas-{local_state}.mp4'),
                ('dark', 'animations-darkmode', f'atlas-{local_state}-darkmode.mp4'),
            ):
                url = entry.get(mode)
                if not valid_avatar_url(url):
                    continue
                try:
                    raw = await _fetch_gadget_bytes(session, url, max_bytes=16 * 1024 * 1024)
                except Exception:
                    continue
                if raw:
                    target = synced_dir / folder / suffix
                    _write_atomic(target, raw)
                    bucket = 'animations' if mode == 'light' else 'animations_darkmode'
                    manifest[bucket][local_state] = str(target.relative_to(synced_dir))
                    saved_files.append(suffix)

    if not saved_files:
        return None
    _write_atomic(synced_dir / 'manifest.json', json.dumps(manifest, indent=2).encode('utf-8'))
    return {'ok': True, 'source': 'gadget_identity', 'updated_ms': manifest['updated_ms'], 'files': saved_files}


async def _sync_from_vm_manifest(session, synced_dir: Path) -> dict | None:
    try:
        raw_manifest = await read_vm_file(session, VM_AVATAR_MANIFEST, max_bytes=256 * 1024)
    except FileNotFoundError:
        return None
    data = json.loads(raw_manifest.decode('utf-8'))
    if not isinstance(data, dict):
        raise ValueError('Invalid VM avatar manifest format')

    saved_files = []
    manifest = {
        'source': 'vm_fs',
        'updated_ms': data.get('updated_ms'),
        'synced_at': int(time.time()),
        'stills': {},
        'animations': {},
        'animations_darkmode': {},
    }
    base_dir = data.get('base_dir', 'workspace/avatars').strip().strip('/')

    def vm_path(rel: str) -> str:
        rel_clean = rel.strip().lstrip('/')
        return rel_clean if rel_clean.startswith('workspace/') else f'{base_dir}/{rel_clean}'

    cutout_rel = data.get('cutout')
    if isinstance(cutout_rel, str) and cutout_rel.strip():
        raw = await read_vm_file(session, vm_path(cutout_rel))
        _validate_image_bytes(raw, 'cutout')
        target = synced_dir / 'atlas-cutout.png'
        _write_atomic(target, raw)
        manifest['cutout'] = 'atlas-cutout.png'
        saved_files.append('atlas-cutout.png')

    for key, mode, filename in (('still', 'light', 'atlas-still.webp'), ('still_dark', 'dark', 'atlas-still-darkmode.webp')):
        rel = data.get(key)
        if isinstance(rel, str) and rel.strip():
            raw = await read_vm_file(session, vm_path(rel))
            _validate_image_bytes(raw, mode)
            target = synced_dir / 'stills' / filename
            _write_atomic(target, raw)
            manifest['stills'][mode] = str(target.relative_to(synced_dir))
            saved_files.append(filename)

    if not saved_files:
        return None
    _write_atomic(synced_dir / 'manifest.json', json.dumps(manifest, indent=2).encode('utf-8'))
    return {'ok': True, 'source': 'vm_fs', 'updated_ms': manifest['updated_ms'], 'files': saved_files}


async def sync_atlas_avatar(session, store_directory: Path) -> dict:
    """Fetch Atlas's latest avatar stills/clips from the VM into store_directory/atlas-synced."""
    synced_dir = Path(store_directory) / 'atlas-synced'
    synced_result = await _sync_from_gadget_identity(session, synced_dir)
    if synced_result is not None:
        return synced_result
    fs_result = await _sync_from_vm_manifest(session, synced_dir)
    if fs_result is not None:
        return fs_result
    raise RuntimeError(
        'No synced avatar returned by /api/gadget/identity or ~/workspace/avatars/manifest.json. '
        'Ask Atlas to publish its updated avatar files first.'
    )


def synced_asset_root(store_directory: Path) -> Path | None:
    """Return store_directory/atlas-synced if a synced manifest or still exists."""
    root = Path(store_directory) / 'atlas-synced'
    if (root / 'manifest.json').is_file() or (root / 'atlas-cutout.png').is_file() or (root / 'stills' / 'atlas-still.webp').is_file():
        return root
    return None


def avatar_publish_prompt() -> str:
    """Return a copyable prompt asking Atlas to publish updated avatar assets on its VM."""
    return (
        'Please save your latest Atlas avatar cutout/still/animation files into `~/workspace/avatars/` '
        'and write `~/workspace/avatars/manifest.json` with keys like '
        '`{"cutout": "atlas-cutout.png", "still": "atlas-still.webp", "still_dark": "atlas-still-darkmode.webp"}` '
        'so MuseBridge can sync your updated look.'
    )
