import asyncio
import base64
import json
import os

os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication
import pytest

from musebridge.app import Window, Worker
from musebridge.avatar_sync import sync_atlas_avatar, synced_asset_root
from musebridge.catalog import Catalog
from musebridge.remote_sync import (
    SIDE_CHAT_MANIFEST_PATH,
    attach_remote_conversation,
    discover_remote_chats,
    is_remote_conversation,
    read_vm_file,
    sync_chat_history,
)
from musebridge.storage import Store


def _app():
    return QApplication.instance() or QApplication([])


def _png_bytes(color='#514797') -> bytes:
    _app()
    img = QImage(32, 32, QImage.Format.Format_ARGB32)
    img.fill(QColor(color))
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    assert img.save(buf, 'PNG')
    return bytes(buf.data())


class FakeSession:
    def __init__(self, files=None, history=None, identity=None, gadget_bytes=None):
        self.files = files or {}
        self.history = history or {}
        self.identity = identity
        self.gadget_bytes = gadget_bytes or {}
        self.requests = []

    async def request(self, method, path, body=b'', *, headers=None, timeout=60, service='daemon'):
        self.requests.append((method, path, service))
        if service == 'gadget' and path == '/api/gadget/identity':
            if self.identity is None:
                return {'ok': False, 'status': 404, 'response': None}
            return {'ok': True, 'status': 200, 'response': self.identity}
        if method == 'POST' and path == '/fs/read':
            req = json.loads(body.decode('utf-8'))
            data = self.files.get(req['path'])
            if data is None:
                return {'ok': False, 'status': 404, 'response': None}
            offset = req['offset']
            length = req['len']
            chunk = data[offset:offset + length]
            return {
                'ok': True,
                'status': 200,
                'response': {
                    'ok': True,
                    'result': {
                        'data_base64': base64.b64encode(chunk).decode('ascii'),
                        'eof': offset + len(chunk) >= len(data),
                    },
                },
            }
        if method == 'GET' and path.startswith('/chat/history'):
            for sid, msgs in self.history.items():
                if f'session_id={sid}' in path:
                    return {'ok': True, 'status': 200, 'response': {'result': {'messages': msgs}}}
            return {'ok': True, 'status': 200, 'response': {'result': {'messages': self.history.get('main', [])}}}
        return {'ok': False, 'status': 404, 'response': None}

    async def fetch_gadget_bytes(self, path, *, max_bytes=8 * 1024 * 1024):
        if path not in self.gadget_bytes:
            raise RuntimeError(f'Missing {path}')
        return self.gadget_bytes[path]


def test_attach_remote_conversation_dedupes_and_unarchives(tmp_path):
    catalog = Catalog(tmp_path)
    try:
        first = attach_remote_conversation(catalog, 'sid-android-1', title='Phone Research')
        assert first['created'] is True
        assert first['remote_id'] == 'sid-android-1'
        assert is_remote_conversation(catalog, first['id'])

        catalog.archive_conversation(first['id'], True)
        second = attach_remote_conversation(catalog, 'sid-android-1', title='Phone Research v2')
        assert second['created'] is False
        assert second['id'] == first['id']
        assert second['archived'] == 0
        assert second['title'] == 'Phone Research v2'
    finally:
        catalog.close()


def test_read_vm_file_chunks_and_enforces_max_bytes():
    session = FakeSession(files={'workspace/big.bin': b'A' * 100})
    content = asyncio.run(read_vm_file(session, 'workspace/big.bin', chunk_size=16))
    assert content == b'A' * 100
    with pytest.raises(ValueError):
        asyncio.run(read_vm_file(session, 'workspace/big.bin', max_bytes=50, chunk_size=16))
    with pytest.raises(FileNotFoundError):
        asyncio.run(read_vm_file(session, 'workspace/missing.bin'))


def test_discover_remote_chats_and_sync_history(tmp_path):
    catalog = Catalog(tmp_path)
    try:
        manifest = json.dumps({
            'chats': [{'session_id': 'android-abc-123', 'title': 'Weekend Ideas'}]
        }).encode('utf-8')
        session = FakeSession(
            files={SIDE_CHAT_MANIFEST_PATH: manifest},
            history={
                'android-abc-123': [
                    {'id': 'm1', 'role': 'user', 'text': 'Hey Atlas from Android'},
                    {'id': 'm2', 'role': 'assistant', 'text': 'Hello!'},
                ]
            },
        )
        chats = asyncio.run(discover_remote_chats(session, catalog))
        assert len(chats) == 1
        cid = chats[0]['id']
        count = asyncio.run(sync_chat_history(session, catalog, cid))
        assert count == 2
        msgs = catalog.messages(cid)
        assert [(m['role'], m['text']) for m in msgs] == [
            ('You', 'Hey Atlas from Android'),
            ('Muse', 'Hello!'),
        ]
    finally:
        catalog.close()


def test_sync_avatar_from_gadget_identity_and_vm_fallback(tmp_path):
    png = _png_bytes('#2c7a7b')
    url_light = '/api/gadget/identity/avatar?kind=still&theme=light'
    url_dark = '/api/gadget/identity/avatar?kind=still&theme=dark'
    session = FakeSession(
        identity={
            'ok': True,
            'result': {
                'updated_ms': 123456789,
                'avatar': {
                    'image': {'light': url_light, 'dark': url_dark},
                    'still_renditions': {'sizes': [256, 512], 'formats': ['webp']},
                },
            },
        },
        gadget_bytes={
            url_light + '&size=512&format=webp': png,
            url_dark + '&size=512&format=webp': png,
        },
    )
    res = asyncio.run(sync_atlas_avatar(session, tmp_path / 'store1'))
    assert res['ok'] and res['source'] == 'gadget_identity'
    assert synced_asset_root(tmp_path / 'store1') is not None

    # Fallback route when /api/gadget/identity is 404.
    fs_manifest = json.dumps({'cutout': 'new-atlas.png', 'still': 'still.png'}).encode('utf-8')
    session2 = FakeSession(
        files={
            'workspace/avatars/manifest.json': fs_manifest,
            'workspace/avatars/new-atlas.png': png,
            'workspace/avatars/still.png': png,
        }
    )
    res2 = asyncio.run(sync_atlas_avatar(session2, tmp_path / 'store2'))
    assert res2['ok'] and res2['source'] == 'vm_fs'
    assert (tmp_path / 'store2' / 'atlas-synced' / 'atlas-cutout.png').is_file()


def test_sidebar_active_live_includes_main_and_remote_chats_and_companion_uses_synced_avatar(tmp_path):
    _app()
    png = _png_bytes('#c53030')
    synced = tmp_path / 'atlas-synced'
    synced.mkdir(parents=True)
    (synced / 'atlas-cutout.png').write_bytes(png)
    (synced / 'manifest.json').write_text('{"source":"vm_fs"}', encoding='utf-8')

    w = Window(Worker(Store(tmp_path)))
    try:
        assert 'main' in w.active_nav_items
        attached = w.worker.link_remote_chat('android-live-99', title='Mobile Atlas Chat', pull_history=False)
        w.refresh_conversations()
        assert attached['id'] in w.nav_items
        assert attached['id'] in w.active_nav_items
        assert w.nav_items[attached['id']].text(1) == 'Remote'
        assert not w.companion.face.frame.isNull()
        assert w.companion._asset_root() == synced
    finally:
        w.close()
