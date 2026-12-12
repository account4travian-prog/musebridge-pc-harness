import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import base64
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import struct
import time
from types import SimpleNamespace
import zlib

from PIL import Image
import pytest
from PySide6.QtCore import QObject, QIODevice, QThread
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from musebridge.catalog import Catalog
from musebridge.inbox_client import InboxUnavailable, submit, status
from musebridge.local_inbox import (InboxRegistry, install_local_inbox, pipe_name,
                                    FRAME_TIMEOUT_MS, MAX_FRAME_BYTES, MAX_IMAGE_BYTES)
from musebridge.request_queue import RequestQueue


@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])


def pump(app, predicate, timeout=2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(.005)
    app.processEvents()
    return predicate()


@pytest.fixture
def pipe(app, tmp_path):
    catalog = Catalog(tmp_path)
    cid = catalog.create_conversation('Pipe work')['id']
    registry = InboxRegistry(catalog)
    row, secret = registry.create('Pipe', cid)
    queue = RequestQueue(catalog)
    parent = QObject()
    notices = []
    server = install_local_inbox(parent, tmp_path, registry, queue, catalog, notices.append)
    yield catalog, cid, registry, secret, queue, server, tmp_path, notices
    registry.close_listener()
    app.processEvents()
    catalog.close()


def connect(app, directory):
    socket = QLocalSocket()
    socket.connectToServer(pipe_name(directory), QIODevice.OpenModeFlag.ReadWrite)
    assert socket.waitForConnected(500)
    app.processEvents()
    return socket


def test_stdlib_client_roundtrip_and_pipe_cannot_resume_hold(app, pipe):
    catalog, cid, registry, secret, queue, server, directory, _ = pipe
    assert server.socketOptions() == QLocalServer.SocketOption.UserAccessOption
    assert QThread.currentThread() == app.thread()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(submit, pipe_name(directory), secret, 'roundtrip', 'pipe work', inbox='Pipe')
        assert pump(app, future.done, 6)
        reply = future.result()
        assert reply['ok'] and reply['delivery'] == 'held'
        assert cid in queue.held and cid not in queue.enabled and queue.claim(cid) is None
        future = pool.submit(status, pipe_name(directory), secret, reply['id'], inbox='Pipe')
        assert pump(app, future.done, 6)
        assert future.result() == {'ok': True, 'id': reply['id'], 'state': 'pending'}


def test_slow_client_is_closed_at_five_seconds_without_reply(app, pipe):
    catalog, cid, _, _, queue, server, directory, _ = pipe
    socket = connect(app, directory)
    # The budget starts at server acceptance. connect() pumps the shared Qt
    # event loop, which can run unrelated callbacks before returning to us.
    # Starting a new stopwatch here incorrectly labels that time as early expiry.
    state = next(iter(server._inbox_clients.values()))
    started = state['deadline'] - FRAME_TIMEOUT_MS / 1000
    socket.write(b'{')
    # Generous upper bound: under a loaded full-suite run the 5 s timer can fire late.
    assert pump(app, lambda: socket.state() == QLocalSocket.LocalSocketState.UnconnectedState, 10)
    elapsed = time.monotonic() - started
    assert 4.5 <= elapsed <= 10
    assert bytes(socket.readAll()) == b'' and queue.rows(cid) == []
    assert not server._inbox_clients


def test_oversized_frame_dropped_without_reply(app, pipe):
    _, cid, _, _, queue, server, directory, _ = pipe
    socket = connect(app, directory)
    socket.write(b'x' * (MAX_FRAME_BYTES + 1))
    assert pump(app, lambda: socket.state() == QLocalSocket.LocalSocketState.UnconnectedState, 4)
    assert bytes(socket.readAll()) == b'' and queue.rows(cid) == []


def test_fifth_concurrent_client_is_refused(app, pipe):
    _, cid, _, _, queue, server, directory, _ = pipe
    sockets = [connect(app, directory) for _ in range(4)]
    try:
        assert pump(app, lambda: len(server._inbox_clients) == 4)
        fifth = connect(app, directory)
        assert pump(app, lambda: fifth.state() == QLocalSocket.LocalSocketState.UnconnectedState)
        assert len(server._inbox_clients) == 4
        assert queue.rows(cid) == []
    finally:
        for socket in sockets:
            socket.abort()
        assert pump(app, lambda: not server._inbox_clients)


@pytest.mark.parametrize('fault', ['handler', 'write', 'read', 'disconnect', 'timer'])
def test_slot_exceptions_release_capacity_and_next_client_works(app, pipe, monkeypatch, fault):
    import musebridge.local_inbox as module
    _, _, _, secret, _, server, directory, _ = pipe
    sockets = [connect(app, directory) for _ in range(4)]
    assert pump(app, lambda: len(server._inbox_clients) == 4)
    fifth = connect(app, directory)
    assert pump(app, lambda: fifth.state() == QLocalSocket.LocalSocketState.UnconnectedState)

    def fail(*_args, **_kwargs):
        raise RuntimeError('injected slot failure')

    data = dict(v=1, op='submit', inbox='Pipe', secret=secret, key='fault', text='work')
    frame = json.dumps(data).encode() + b'\n'
    with monkeypatch.context() as patch:
        if fault == 'handler':
            patch.setattr(module, 'handle', fail)
        else:
            for socket, state in list(server._inbox_clients.items()):
                if fault == 'timer':
                    patch.setattr(state['timer'], 'stop', fail)
                else:
                    method = {'write': 'write', 'read': 'read', 'disconnect': 'disconnectFromServer'}[fault]
                    patch.setattr(socket, method, fail)
        for socket in sockets:
            socket.write(frame)
        assert pump(app, lambda: not server._inbox_clients)
        assert all(socket.state() == QLocalSocket.LocalSocketState.UnconnectedState
                   for socket in sockets) or pump(app, lambda: all(
                       socket.state() == QLocalSocket.LocalSocketState.UnconnectedState for socket in sockets))

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(submit, pipe_name(directory), secret, 'after-fault', 'work', inbox='Pipe')
        assert pump(app, future.done, 6)
        assert future.result()['ok']
    assert pump(app, lambda: not server._inbox_clients)


def test_no_listener_until_enabled_refresh_and_delete(app, tmp_path):
    catalog = Catalog(tmp_path)
    registry = InboxRegistry(catalog)
    queue = RequestQueue(catalog)
    parent = QObject()
    try:
        assert install_local_inbox(parent, tmp_path, registry, queue, catalog, lambda _: None) is None
        assert registry.refresh() is None
        with pytest.raises(InboxUnavailable):
            submit(pipe_name(tmp_path), 'incorrect', 'x', 'work', timeout=.15, inbox='Missing')
        cid = catalog.create_conversation('Enabled')['id']
        row, secret = registry.create('Enabled', cid)
        server = registry.refresh()
        assert server.isListening()
        registry.set_enabled(row['id'], False)
        assert registry.refresh() is None and not server.isListening()
        registry.set_enabled(row['id'], True)
        assert registry.refresh() is server and server.isListening()
        registry.delete(row['id'])
        assert registry.refresh() is None and not server.isListening()
        registry.close_listener()
        assert registry.refresh() is None
    finally:
        registry.close_listener()
        catalog.close()


def test_aborted_clients_and_shutdown_release_all_sockets(app, pipe):
    _, cid, registry, _, queue, server, directory, _ = pipe
    for _ in range(10):
        socket = connect(app, directory)
        socket.write(b'{')
        socket.abort()
        assert pump(app, lambda: not server._inbox_clients)
    socket = connect(app, directory)
    registry.close_listener()
    assert pump(app, lambda: socket.state() == QLocalSocket.LocalSocketState.UnconnectedState)
    assert not server.isListening() and not server._inbox_clients
    assert queue.rows(cid) == []


def test_listener_lockout_activity_once(app, pipe):
    _, _, _, _, _, _, directory, notices = pipe
    with ThreadPoolExecutor(max_workers=1) as pool:
        for index in range(11):
            future = pool.submit(submit, pipe_name(directory), 'incorrect', str(index), 'work', inbox='Pipe')
            assert pump(app, future.done, 6)
            assert future.result()['error'] == ('refused' if index < 10 else 'locked_out')
    assert len(notices) == 1


def maximum_image():
    # Exact SDK byte ceiling AND maximum permitted cumulative decode pixels.
    stream = BytesIO()
    Image.new('L', (8000, 5000), 128).save(stream, format='PNG')
    raw = stream.getvalue()
    padding = b'\x00' * (MAX_IMAGE_BYTES - len(raw) - 12)
    kind = b'paDd'
    chunk = struct.pack('>I', len(padding)) + kind + padding
    chunk += struct.pack('>I', zlib.crc32(kind + padding))
    result = raw[:-12] + chunk + raw[-12:]
    assert len(result) == MAX_IMAGE_BYTES
    return result


def test_maximum_image_gui_handler_time(app, pipe, monkeypatch):
    import musebridge.local_inbox as module
    _, cid, _, secret, queue, _, directory, _ = pipe
    raw = maximum_image()
    original = module.handle
    elapsed = []

    def measured(*args):
        assert QThread.currentThread() == app.thread()
        start = time.perf_counter()
        result = original(*args)
        elapsed.append((time.perf_counter() - start) * 1000)
        return result

    monkeypatch.setattr(module, 'handle', measured)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(submit, pipe_name(directory), secret, 'maximum', 'image work',
                             raw, 'image/png', inbox='Pipe')
        assert pump(app, future.done, 8)
        assert future.result()['ok']
    assert len(elapsed) == 1
    assert bytes(queue.catalog.rows('SELECT image FROM request_queue_v1')[0]['image']) == raw
    print('MB-38 maximum image GUI handler: %.3f ms (2097152 bytes, 40000000 pixels)' % elapsed[0])


def test_client_times_out_if_server_does_not_read(app, pipe):
    _, _, _, secret, _, _, directory, _ = pipe
    # Deliberately do not pump the GUI while the client waits.
    start = time.monotonic()
    with pytest.raises(InboxUnavailable):
        submit(pipe_name(directory), secret, 'timeout', 'work', timeout=.15, inbox='Pipe')
    assert time.monotonic() - start < .7


def test_inbox_dialog_secret_lifecycle_and_controls(app, pipe):
    from musebridge.inbox_ui import InboxDialog
    _, cid, registry, secret, queue, _, directory, _ = pipe
    dialog = InboxDialog(None, registry, cid, directory)
    assert not dialog.copy_secret.isEnabled() and dialog.secret_view.text() == ''
    assert 'cannot be shown again' in dialog.secret_view.placeholderText()
    dialog.regenerate()
    new_secret = dialog.secret
    assert dialog.copy_secret.isEnabled() and dialog.secret_view.text() == new_secret
    assert registry.verify('Pipe', secret) is None
    dialog.toggle()
    assert not dialog.row['enabled']
    dialog.toggle()
    assert dialog.row['enabled']
    assert cid in queue.held and cid not in queue.enabled
    dialog.accept()
    assert dialog.secret is None and dialog.secret_view.text() == ''
    reopened = InboxDialog(None, registry, cid, directory)
    assert not reopened.copy_secret.isEnabled()
    reopened.delete()
    assert not registry.list() and not registry.refresh()
    reopened.accept()


def test_inbox_dialog_error_survives_timer_refresh_until_retry(app, pipe, monkeypatch):
    from musebridge.inbox_ui import InboxDialog
    _, cid, registry, _, _, _, directory, _ = pipe
    dialog = InboxDialog(None, registry, cid, directory)
    original = registry.refresh

    def fail():
        raise OSError('injected listener failure')

    try:
        monkeypatch.setattr(registry, 'refresh', fail)
        dialog.toggle()
        error = dialog.state.text()
        assert 'listener is unavailable' in error
        dialog.timer.timeout.emit()
        dialog.timer.timeout.emit()
        assert dialog.state.text() == error
        monkeypatch.setattr(registry, 'refresh', original)
        dialog.toggle()
        assert dialog.error is None and 'Local inbox enabled.' in dialog.state.text()
    finally:
        dialog.accept()


def test_inbox_dialog_create_error_survives_refresh_until_user_action(app, pipe):
    from musebridge.inbox_ui import InboxDialog
    catalog, _, registry, _, _, _, directory, _ = pipe
    cid = catalog.create_conversation('New inbox')['id']
    dialog = InboxDialog(None, registry, cid, directory)
    try:
        dialog.name.setText('bad!')
        dialog.create()
        error = dialog.state.text()
        assert 'Use 1 to 40' in error
        dialog.timer.timeout.emit()
        assert dialog.state.text() == error
        dialog.name.setText('Valid')
        dialog.name.textEdited.emit('Valid')
        assert dialog.error is None and 'No local inbox exists.' in dialog.state.text()
        dialog.create()
        assert dialog.error is None and 'Local inbox enabled.' in dialog.state.text()
    finally:
        dialog.accept()


def test_queue_button_disables_main_and_preserves_visible_prefix(app, pipe):
    from musebridge.queue_ui import build_queue_page, refresh_queue
    catalog, cid, registry, secret, queue, _, directory, _ = pipe
    window = SimpleNamespace(current_id='main', worker=SimpleNamespace(queue=queue))
    page = build_queue_page(window)
    try:
        refresh_queue(window)
        assert not window.queue_inbox.isEnabled()
        assert window.queue_inbox.toolTip() == 'Local inbox needs a dedicated conversation'
        from musebridge.local_inbox import handle
        data = dict(v=1, op='submit', inbox='Pipe', secret=secret, key='visible', text='work')
        assert handle(registry, queue, catalog, json.dumps(data).encode() + b'\n')['ok']
        window.current_id = cid
        refresh_queue(window)
        assert window.queue_inbox.isEnabled()
        assert window.queue_tree.topLevelItem(0).text(0) == '[Local inbox: Pipe] '
        assert 'Queue held' in window.queue_notice.text()
    finally:
        page.close()
