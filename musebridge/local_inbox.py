"""Owner-granted local queue admission; a pipe request can never resume work."""

import base64
from collections import deque
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
import uuid

from .media import MAX_IMAGE_BYTES, from_bytes


MAX_FRAME_BYTES = MAX_IMAGE_BYTES * 4 // 3 + 70000
FRAME_TIMEOUT_MS = 5000
MAX_CONNECTIONS = 4
MAX_REQUESTS_PER_HOUR = 30
INBOX_PENDING_LIMIT = 90
RATE_WINDOW = 3600
MAX_NAME_FAILURES = 10
MAX_TOTAL_FAILURES = 30
FAILURE_WINDOW = 600
LOCKOUT_SECONDS = 600
MAX_INBOXES = 4
MAX_TEXT_BYTES = 60000
MAX_LOG_ROWS = 2000
NAME_PATTERN = re.compile(r"[A-Za-z0-9 _-]{1,40}\Z")
KEY_PATTERN = re.compile(r"[A-Za-z0-9._:-]{1,128}\Z")

_MESSAGES = {
    'bad_request': 'The request format is invalid.',
    'refused': 'The local inbox is unavailable or access was refused.',
    'archived': 'This conversation is archived.',
    'too_large': 'The request exceeds the size limit.',
    'bad_image': 'The image is invalid.',
    'queue_full': 'This conversation already has 90 pending requests; local inbox admission is full.',
    'rate_limited': 'This inbox has accepted 30 requests in the last hour.',
    'locked_out': 'Local inbox access is locked for ten minutes.',
    'not_found': 'This inbox has no such request.',
    'internal': 'The local inbox could not process the request.',
}


def _error(code, message=None):
    return {'ok': False, 'error': code, 'message': message or _MESSAGES[code]}


def _hash(secret):
    return hashlib.sha256(secret.encode('utf-8', errors='replace')).hexdigest()


class InboxRegistry:
    """Catalog-backed grants with bounded, clock-injectable admission accounting."""

    def __init__(self, catalog, clock=time.time):
        self.catalog = catalog
        self.clock = clock
        self.failures = deque(maxlen=MAX_TOTAL_FAILURES)
        self.locked_until = catalog.rows('SELECT locked_until FROM local_inbox_state_v1 WHERE id=1')[0]['locked_until']
        self.on_lockout = lambda: None
        self.refresh = lambda: None
        self.close_listener = lambda: None

    def list(self):
        return self.catalog.rows('SELECT * FROM local_inboxes_v1 ORDER BY created')

    def _row(self, identifier):
        rows = self.catalog.rows('SELECT * FROM local_inboxes_v1 WHERE id=?', (identifier,))
        if not rows:
            raise ValueError('Local inbox is unavailable')
        return rows[0]

    def create(self, name, conversation_id):
        """Return the grant and its only recoverable copy of the new secret."""
        conversation = self.catalog.conversation(conversation_id)
        if conversation_id == 'main':
            raise ValueError('Local inbox needs a dedicated conversation')
        if conversation['archived']:
            raise ValueError('This conversation is archived')
        if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name):
            raise ValueError('Use 1 to 40 letters, digits, spaces, hyphens or underscores')
        identifier = str(uuid.uuid4())
        secret = 'mbi_' + secrets.token_urlsafe(32)
        now = self.clock()
        with self.catalog.lock, self.catalog.db:
            if len(self.list()) >= MAX_INBOXES:
                raise ValueError('At most four local inboxes can exist')
            try:
                self.catalog.db.execute(
                    'INSERT INTO local_inboxes_v1 VALUES(?,?,?,?,1,?,?)',
                    (identifier, name, conversation_id, _hash(secret), now, now))
            except sqlite3.IntegrityError:
                raise ValueError('The inbox name or conversation already has an inbox') from None
        self.log(identifier, 'created')
        return self._row(identifier), secret

    def regenerate(self, identifier):
        self._row(identifier)
        secret = 'mbi_' + secrets.token_urlsafe(32)
        with self.catalog.lock, self.catalog.db:
            self.catalog.db.execute(
                'UPDATE local_inboxes_v1 SET secret_sha256=?,updated=? WHERE id=?',
                (_hash(secret), self.clock(), identifier))
        self.log(identifier, 'regenerated')
        return secret

    def set_enabled(self, identifier, enabled):
        self._row(identifier)
        with self.catalog.lock, self.catalog.db:
            self.catalog.db.execute('UPDATE local_inboxes_v1 SET enabled=?,updated=? WHERE id=?',
                                    (int(bool(enabled)), self.clock(), identifier))
        self.log(identifier, 'enabled' if enabled else 'disabled')

    def delete(self, identifier):
        self._row(identifier)
        with self.catalog.lock, self.catalog.db:
            self.catalog.db.execute('DELETE FROM local_inboxes_v1 WHERE id=?', (identifier,))
        self.log(identifier, 'deleted')

    def locked_out(self):
        return self.clock() < self.locked_until

    def verify(self, name, secret):
        """Return only an enabled grant; the reply does not say which refusal occurred."""
        if self.locked_out():
            return None
        name = name if isinstance(name, str) else ''
        valid_name = NAME_PATTERN.fullmatch(name)
        lookup_name = name.encode('utf-8', errors='replace').decode('utf-8')
        rows = self.catalog.rows('SELECT * FROM local_inboxes_v1 WHERE name=?', (lookup_name,))
        row = rows[0] if rows else None
        digest = _hash(secret if isinstance(secret, str) else '')
        matches = hmac.compare_digest(digest, row['secret_sha256'] if row else '0' * 64)
        if valid_name and row and row['enabled'] and matches:
            return row
        now = self.clock()
        while self.failures and self.failures[0][0] <= now - FAILURE_WINDOW:
            self.failures.popleft()
        accounting_name = name[:40]
        self.failures.append((now, accounting_name))
        self.log(row['id'] if row else None, 'refused')
        if (sum(failed_name == accounting_name for _, failed_name in self.failures) >= MAX_NAME_FAILURES
                or len(self.failures) >= MAX_TOTAL_FAILURES):
            self.locked_until = now + LOCKOUT_SECONDS
            with self.catalog.lock, self.catalog.db:
                self.catalog.db.execute('UPDATE local_inbox_state_v1 SET locked_until=? WHERE id=1',
                                        (self.locked_until,))
            self.failures.clear()
            self.on_lockout()
        return None

    def log(self, inbox_id, outcome, queue_id=None):
        """Store codes and ids only, retaining the newest bounded history."""
        with self.catalog.lock, self.catalog.db:
            self.catalog.db.execute(
                'INSERT INTO local_inbox_log_v1(inbox_id,at,outcome,queue_id) VALUES(?,?,?,?)',
                (inbox_id, self.clock(), outcome, queue_id))
            self.catalog.db.execute(
                'DELETE FROM local_inbox_log_v1 WHERE id NOT IN '
                '(SELECT id FROM local_inbox_log_v1 ORDER BY id DESC LIMIT ?)', (MAX_LOG_ROWS,))

    def rate_limited(self, identifier):
        since = self.clock() - RATE_WINDOW
        count = self.catalog.rows(
            "SELECT count(*) AS n FROM local_inbox_log_v1 "
            "WHERE inbox_id=? AND outcome='accepted' AND at>?", (identifier, since))[0]['n']
        # Even if other history displaces admission rows, durable queue rows
        # prevent trimming the diagnostic log from renewing the grant's quota.
        retained = self.catalog.rows(
            'SELECT count(*) AS n FROM request_queue_v1 WHERE automatic_request GLOB ? AND created>?',
            ('inbox:' + identifier + ':*', since))[0]['n']
        return max(count, retained) >= MAX_REQUESTS_PER_HOUR


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Repeated JSON field')
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError('Non-finite JSON number')


def handle(registry, queue, catalog, frame_bytes):
    """Validate one frame and admit ordinary pending work without Qt or a loop."""
    try:
        return _handle(registry, queue, catalog, frame_bytes)
    except Exception:
        # Never expose exception arguments: they may include client data.
        return _error('internal')


def _handle(registry, queue, catalog, frame_bytes):
    if registry.locked_out():
        return _error('locked_out')
    if not isinstance(frame_bytes, bytes):
        return _error('bad_request')
    if len(frame_bytes) > MAX_FRAME_BYTES:
        return _error('too_large')
    if not frame_bytes.endswith(b'\n') or b'\n' in frame_bytes[:-1]:
        return _error('bad_request')
    try:
        data = json.loads(frame_bytes.decode('utf-8'), object_pairs_hook=_object,
                          parse_constant=_reject_constant)
    except (ValueError, UnicodeError, RecursionError):
        return _error('bad_request')
    if not isinstance(data, dict):
        return _error('bad_request')
    op = data.get('op')
    common = {'v', 'op', 'inbox', 'secret'}
    allowed = common | ({'key', 'text', 'image'} if op == 'submit' else {'id'})
    if (op not in ('submit', 'status') or type(data.get('v')) is not int or data['v'] != 1
            or set(data) - allowed):
        return _error('bad_request')
    row = registry.verify(data.get('inbox'), data.get('secret'))
    if row is None:
        return _error('refused')
    prefix = 'inbox:' + row['id'] + ':'
    if row['conversation_id'] == 'main':
        return _error('bad_request')
    if op == 'status':
        if not isinstance(data.get('id'), str) or len(data['id']) > 128:
            return _error('bad_request')
        entries = catalog.rows('SELECT id,state,automatic_request FROM request_queue_v1 WHERE id=?',
                               (data['id'],))
        if not entries or not (entries[0]['automatic_request'] or '').startswith(prefix):
            return _error('not_found')
        return {'ok': True, 'id': entries[0]['id'], 'state': entries[0]['state']}
    key = data.get('key')
    if not isinstance(key, str) or not KEY_PATTERN.fullmatch(key):
        return _error('bad_request')
    cid = row['conversation_id']
    # First write wins even when a retry changes its payload or the queue is full.
    with catalog.lock:
        delivery = 'enabled' if cid in queue.enabled and cid not in queue.held else 'held'
        existing = catalog.rows('SELECT id,state FROM request_queue_v1 WHERE automatic_request=?',
                                (prefix + key,))
        if existing:
            return {'ok': True, **existing[0], 'duplicate': True, 'delivery': delivery}
        if catalog.conversation(cid)['archived']:
            return _error('archived')
        text = data.get('text')
        if not isinstance(text, str):
            return _error('bad_request')
        try:
            size = len(text.encode('utf-8'))
        except UnicodeError:
            return _error('bad_request')
        if size > MAX_TEXT_BYTES:
            return _error('too_large')
        while text.startswith('[Local inbox:'):
            text = text.partition('\n')[2]
        image = None
        if 'image' in data:
            source = data['image']
            if not isinstance(source, dict) or set(source) != {'mime', 'base64'}:
                return _error('bad_image')
            if not isinstance(source['base64'], str):
                return _error('bad_image')
            try:
                decoded = base64.b64decode(source['base64'], validate=True)
            except (ValueError, TypeError):
                return _error('bad_image', 'Image data must be valid base64.')
            try:
                image = from_bytes(decoded, source['mime'])
            except ValueError as exc:
                # media.from_bytes guarantees safe, path-free public messages.
                return _error('bad_image', str(exc))
        if not text.strip() and image is None:
            return _error('bad_request')
        if registry.rate_limited(row['id']):
            return _error('rate_limited')
        if catalog.rows("SELECT count(*) AS n FROM request_queue_v1 WHERE conversation_id=? "
                        "AND state='pending'", (cid,))[0]['n'] >= INBOX_PENDING_LIMIT:
            return _error('queue_full')
        identifier = queue.add(cid, '[Local inbox: ' + row['name'] + '] \n' + text, image,
                               automatic_request=prefix + key, resume=False)
        registry.log(row['id'], 'accepted', identifier)
        return {'ok': True, 'id': identifier, 'state': 'pending',
                'duplicate': False, 'delivery': delivery}


def pipe_name(directory):
    from .activation import _server_name
    return _server_name(directory).replace('MuseBridge-activation-', 'MuseBridge-inbox-', 1)


def install_local_inbox(parent, directory, registry, queue, catalog, activity):
    """Install refresh/close hooks; create a current-user pipe only while enabled."""
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtNetwork import QLocalServer

    server = QLocalServer(parent)
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    clients = {}
    stopped = False

    def drop(client, abort=True):
        state = clients.pop(client, None)
        if state is None:
            return
        # Remove first, including on reentrant disconnects or deleted Qt objects.
        actions = [lambda: state['timer'].stop()] if state.get('timer') is not None else []
        if abort:
            actions.append(lambda: client.abort())
        actions.append(lambda: client.deleteLater())
        for action in actions:
            try:
                action()
            except Exception:
                pass

    def guarded(client, callback):
        def slot(*_args):
            try:
                callback()
            except Exception:
                drop(client)
        return slot

    def write_and_close(socket, state, reply):
        try:
            state['replied'] = True
            socket.write(json.dumps(reply, ensure_ascii=True).encode('ascii') + b'\n')
            socket.disconnectFromServer()
            # Bound clients that stop reading their reply too.
            if socket in clients:
                state['timer'].start()
        except Exception:
            drop(socket)

    def close_clients():
        server.close()
        for client in list(clients):
            drop(client)

    def close():
        nonlocal stopped
        stopped = True
        close_clients()

    def refresh():
        if stopped:
            return None
        enabled = any(row['enabled'] for row in registry.list())
        if not enabled:
            close_clients()
            return None
        if not server.isListening() and not server.listen(pipe_name(directory)):
            raise OSError('Could not install local inbox listener')
        return server

    def accept_connections():
        while server.hasPendingConnections():
            client = server.nextPendingConnection()
            if client is None:
                continue
            if len(clients) >= MAX_CONNECTIONS:
                clients[client] = {}
                drop(client)
                continue
            clients[client] = {}
            try:
                client.setReadBufferSize(MAX_FRAME_BYTES + 1)
                timer = QTimer(client)
                clients[client] = {'buffer': bytearray(), 'timer': timer, 'replied': False,
                                   'deadline': time.monotonic() + FRAME_TIMEOUT_MS / 1000}
                timer.setSingleShot(True)
                timer.setTimerType(Qt.TimerType.PreciseTimer)
                timer.setInterval(FRAME_TIMEOUT_MS)
            except Exception:
                drop(client)
                continue

            def collect(socket=client):
                state = clients.get(socket)
                if state is None or state['replied']:
                    return
                if time.monotonic() >= state['deadline']:
                    drop(socket)
                    return
                remaining = MAX_FRAME_BYTES + 1 - len(state['buffer'])
                state['buffer'].extend(bytes(socket.read(min(remaining, socket.bytesAvailable()))))
                if len(state['buffer']) > MAX_FRAME_BYTES:
                    drop(socket)
                    return
                if b'\n' not in state['buffer']:
                    return
                state['timer'].stop()
                reply = handle(registry, queue, catalog, bytes(state['buffer']))
                write_and_close(socket, state, reply)

            collect = guarded(client, collect)

            def disconnected(socket=client, collect_frame=collect):
                # Qt can report disconnect with unread buffered bytes.
                collect_frame()
                if socket in clients:
                    QTimer.singleShot(0, guarded(socket, lambda s=socket: drop(s, abort=False)))

            try:
                client.readyRead.connect(collect)
                client.disconnected.connect(guarded(client, disconnected))
                timer.timeout.connect(guarded(client, lambda socket=client: drop(socket)))
                timer.start()
                collect()
            except Exception:
                drop(client)

    server.newConnection.connect(guarded(None, accept_connections))
    server.refresh = refresh
    server.close_inbox = close
    server._inbox_clients = clients
    registry.refresh = refresh
    registry.close_listener = close
    registry.on_lockout = lambda: activity('Local inbox access locked for ten minutes after failed secrets.')
    return refresh()
