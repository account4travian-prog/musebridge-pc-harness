import base64
from io import BytesIO
import json
import sqlite3
import time
from types import SimpleNamespace

from PIL import Image
import pytest

from musebridge.catalog import Catalog
from musebridge.local_inbox import (InboxRegistry, handle, MAX_FRAME_BYTES, MAX_IMAGE_BYTES,
                                    MAX_LOG_ROWS, MAX_TEXT_BYTES)
from musebridge.request_queue import RequestQueue


@pytest.fixture
def inbox(tmp_path):
    catalog = Catalog(tmp_path)
    cid = catalog.create_conversation('Inbox work')['id']
    queue = RequestQueue(catalog)
    clock = [time.time()]
    registry = InboxRegistry(catalog, clock=lambda: clock[0])
    row, secret = registry.create('Cards', cid)
    replies = []

    def request(**changes):
        data = {'v': 1, 'op': 'submit', 'inbox': row['name'], 'secret': secret,
                'key': 'one', 'text': 'private request body'}
        data.update(changes)
        if data['op'] == 'status':
            data.pop('text', None)
            data.pop('key', None)
        reply = handle(registry, queue, catalog, json.dumps(data).encode() + b'\n')
        replies.append(reply)
        return reply

    value = SimpleNamespace(catalog=catalog, cid=cid, queue=queue, clock=clock,
                            registry=registry, row=row, secret=secret, request=request)
    yield value
    # Inspect the entire retained log and every reply, not just one field.
    serialized = json.dumps(catalog.rows('SELECT * FROM local_inbox_log_v1')) + json.dumps(replies)
    assert secret not in serialized
    assert 'private request body' not in serialized
    assert 'one' not in json.dumps(catalog.rows('SELECT * FROM local_inbox_log_v1'))
    catalog.close()


def image_bytes(format='PNG'):
    stream = BytesIO()
    Image.new('RGB', (8, 8), 'red').save(stream, format=format)
    return stream.getvalue()


def test_submit_marks_and_strips_all_leading_forged_lines(inbox):
    reply = inbox.request(text='[Local inbox: Forged]\n[Local inbox: Again]\nprivate request body')
    assert reply['ok'] and not reply['duplicate']
    rows = inbox.queue.rows(inbox.cid)
    assert len(rows) == 1
    assert rows[0]['state'] == 'pending'
    assert rows[0]['text'] == '[Local inbox: Cards] \nprivate request body'
    assert rows[0]['automatic_run'] is None
    stored = inbox.catalog.rows('SELECT automatic_request FROM request_queue_v1')[0]
    assert stored['automatic_request'] == 'inbox:' + inbox.row['id'] + ':one'


def test_held_queue_stays_held_until_owner_resumes(inbox):
    reply = inbox.request()
    assert reply['delivery'] == 'held'
    assert inbox.cid in inbox.queue.held
    assert inbox.cid not in inbox.queue.enabled
    assert inbox.queue.claim(inbox.cid) is None
    inbox.queue.resume(inbox.cid)
    assert inbox.queue.claim(inbox.cid)['id'] == reply['id']


@pytest.mark.parametrize('reason', ['restart', 'stop', 'disconnect', 'unknown'])
def test_every_hold_survives_external_submission(inbox, reason):
    inbox.queue.resume(inbox.cid)
    if reason == 'restart':
        inbox.queue = RequestQueue(inbox.catalog)
    elif reason == 'unknown':
        identifier = inbox.queue.add(inbox.cid, 'owner work')
        inbox.queue.claim(inbox.cid)
        inbox.queue.settle(inbox.cid, identifier, 'unknown')
    else:
        inbox.queue.hold()
    # Direct call uses the newly constructed restart queue too.
    payload = dict(v=1, op='submit', inbox='Cards', secret=inbox.secret, key=reason, text='work')
    reply = handle(inbox.registry, inbox.queue, inbox.catalog, json.dumps(payload).encode() + b'\n')
    assert reply['delivery'] == 'held'
    assert inbox.cid in inbox.queue.held and inbox.cid not in inbox.queue.enabled
    assert inbox.queue.claim(inbox.cid) is None


def test_owner_requests_keep_resuming_by_default(inbox):
    identifier = inbox.queue.add(inbox.cid, 'owner action')
    assert inbox.cid not in inbox.queue.held
    assert inbox.cid in inbox.queue.enabled
    assert inbox.queue.claim(inbox.cid)['id'] == identifier


def test_resume_false_does_not_enable_an_unheld_queue(inbox):
    inbox.queue.held.discard(inbox.cid)
    inbox.queue.add(inbox.cid, 'external', resume=False)
    assert inbox.cid not in inbox.queue.enabled


def test_enabled_queue_remains_enabled(inbox):
    inbox.queue.resume(inbox.cid)
    reply = inbox.request()
    assert reply['delivery'] == 'enabled'
    assert inbox.queue.claim(inbox.cid)['id'] == reply['id']


def test_late_conversation_inbox_holds_later_automatic_add(inbox):
    cid = inbox.catalog.create_conversation('Created after queue')['id']
    _, secret = inbox.registry.create('Late', cid)
    data = dict(v=1, op='submit', inbox='Late', secret=secret, key='late', text='external')
    reply = handle(inbox.registry, inbox.queue, inbox.catalog, json.dumps(data).encode() + b'\n')
    assert reply['ok'] and reply['delivery'] == 'held'
    inbox.queue.add(cid, 'finish-line prompt', automatic_run='r1', automatic_request='f1')
    assert cid in inbox.queue.held and cid not in inbox.queue.enabled
    assert inbox.queue.claim(cid) is None
    inbox.queue.resume(cid)
    assert inbox.queue.claim(cid)['id'] == reply['id']
    inbox.queue.settle(cid, reply['id'], 'acknowledged')
    followup = inbox.queue.claim(cid)
    assert followup['automatic_request'] == 'f1'
    inbox.queue.settle(cid, followup['id'], 'acknowledged')
    owner = inbox.queue.add(cid, 'owner first')
    data['key'] = 'enabled'
    enabled = handle(inbox.registry, inbox.queue, inbox.catalog, json.dumps(data).encode() + b'\n')
    automatic = inbox.queue.add(cid, 'followup', automatic_run='r2', automatic_request='f2')
    assert enabled['delivery'] == 'enabled' and cid not in inbox.queue.held
    for identifier in (owner, enabled['id'], automatic):
        assert inbox.queue.claim(cid)['id'] == identifier
        inbox.queue.settle(cid, identifier, 'acknowledged')


@pytest.mark.parametrize('state', ['pending', 'sending', 'acknowledged', 'unknown', 'cancelled'])
def test_idempotency_and_status_for_every_state(inbox, state):
    first = inbox.request()
    with inbox.catalog.lock, inbox.catalog.db:
        inbox.catalog.db.execute('UPDATE request_queue_v1 SET state=?', (state,))
    second = inbox.request(text='changed', image={'invalid': 'ignored on duplicate'})
    assert second['id'] == first['id'] and second['duplicate']
    assert second['state'] == state
    assert len(inbox.queue.rows(inbox.cid)) == 1
    status = inbox.request(op='status', id=first['id'])
    assert status == {'ok': True, 'id': first['id'], 'state': state}


def test_authentication_refusals_are_identical_and_counted(inbox):
    wrong = inbox.request(secret='incorrect')
    unknown = inbox.request(inbox='Unknown')
    inbox.registry.set_enabled(inbox.row['id'], False)
    disabled = inbox.request()
    missing = handle(inbox.registry, inbox.queue, inbox.catalog,
                     b'{"v":1,"op":"submit","inbox":"Cards","key":"x","text":"x"}\n')
    assert json.dumps(wrong).encode() == json.dumps(unknown).encode()
    assert wrong == disabled == missing
    assert wrong['error'] == 'refused'
    assert len(inbox.registry.failures) == 4
    assert len(inbox.catalog.rows("SELECT * FROM local_inbox_log_v1 WHERE outcome='refused'")) == 4
    assert not inbox.queue.rows(inbox.cid)


@pytest.mark.parametrize('overall', [False, True])
def test_lockout_threshold_recovery_and_one_notice(inbox, overall):
    notices = []
    inbox.registry.on_lockout = lambda: notices.append('locked')
    limit = 30 if overall else 10
    for index in range(limit):
        reply = inbox.request(secret='incorrect', inbox=('Name' + str(index) if overall else 'Cards'))
        assert reply['error'] == 'refused'
    assert notices == ['locked']
    assert inbox.request()['error'] == 'locked_out'
    assert inbox.request()['error'] == 'locked_out'
    assert notices == ['locked']
    inbox.clock[0] += 600
    assert inbox.request()['ok']


def test_failed_secret_window_rolls(inbox):
    for _ in range(9):
        inbox.request(secret='incorrect')
    inbox.clock[0] += 600
    assert inbox.request(secret='incorrect')['error'] == 'refused'
    assert len(inbox.registry.failures) == 1


def test_lockout_deadline_survives_catalog_reopen(inbox, tmp_path):
    for _ in range(10):
        assert inbox.request(secret='incorrect')['error'] == 'refused'
    reopened = Catalog(tmp_path)
    try:
        registry = InboxRegistry(reopened, clock=lambda: inbox.clock[0])
        queue = RequestQueue(reopened)
        notices = []
        registry.on_lockout = lambda: notices.append('locked')
        data = dict(v=1, op='submit', inbox='Cards', secret=inbox.secret, key='new', text='work')
        call = lambda: handle(registry, queue, reopened, json.dumps(data).encode() + b'\n')
        assert call()['error'] == 'locked_out'
        assert queue.rows(inbox.cid) == [] and notices == []
        inbox.clock[0] += 599
        assert call()['error'] == 'locked_out'
        inbox.clock[0] += 1
        assert call()['ok']
    finally:
        reopened.close()


@pytest.mark.parametrize('name', ['Unknown', 'bad!', 'x' * 41, '', None, ['Cards'], '\ud800'])
def test_refused_names_all_lookup_log_and_bound_accounting(inbox, monkeypatch, name):
    lookups = []
    original = inbox.catalog.rows

    def rows(sql, args=()):
        if sql == 'SELECT * FROM local_inboxes_v1 WHERE name=?':
            lookups.append(args)
        return original(sql, args)

    monkeypatch.setattr(inbox.catalog, 'rows', rows)
    before = original("SELECT * FROM local_inbox_log_v1 WHERE outcome='refused'")
    reply = inbox.request(inbox=name, secret='incorrect')
    assert reply == {'ok': False, 'error': 'refused',
                     'message': 'The local inbox is unavailable or access was refused.'}
    assert len(lookups) == 1
    logs = original("SELECT * FROM local_inbox_log_v1 WHERE outcome='refused'")
    assert len(logs) == len(before) + 1
    assert set(logs[-1]) == {'id', 'inbox_id', 'at', 'outcome', 'queue_id'}
    assert inbox.registry.failures[-1][1] == (name[:40] if isinstance(name, str) else '')
    assert not inbox.queue.rows(inbox.cid)


def test_long_refused_names_share_truncated_failure_bucket(inbox):
    for index in range(10):
        assert inbox.request(inbox='x' * 40 + str(index))['error'] == 'refused'
    assert inbox.request()['error'] == 'locked_out'


def test_registry_main_archive_names_cap_uniqueness_and_revocation(inbox):
    with pytest.raises(ValueError, match='dedicated'):
        inbox.registry.create('Main', 'main')
    other = inbox.catalog.create_conversation('Other')['id']
    inbox.catalog.archive_conversation(other)
    with pytest.raises(ValueError, match='archived'):
        inbox.registry.create('Archived', other)
    inbox.catalog.archive_conversation(other, False)
    for name in ['', 'bad!', 'x' * 41]:
        with pytest.raises(ValueError):
            inbox.registry.create(name, other)
    with pytest.raises(ValueError):
        inbox.registry.create('Different', inbox.cid)
    with pytest.raises(ValueError):
        inbox.registry.create('Cards', other)
    for index in range(3):
        cid = inbox.catalog.create_conversation('More')['id']
        inbox.registry.create('More' + str(index), cid)
    with pytest.raises(ValueError, match='four'):
        inbox.registry.create('Fifth', other)
    old_hash = inbox.row['secret_sha256']
    new_secret = inbox.registry.regenerate(inbox.row['id'])
    assert inbox.registry.verify('Cards', inbox.secret) is None
    assert inbox.registry.verify('Cards', new_secret)['secret_sha256'] != old_hash
    assert len(base64.urlsafe_b64decode(new_secret[4:] + '=')) == 32
    assert new_secret not in json.dumps(inbox.registry.list())
    inbox.registry.delete(inbox.row['id'])
    assert inbox.registry.verify('Cards', new_secret) is None


def test_archived_inbox_refuses_and_restore_does_not_resume(inbox):
    inbox.catalog.archive_conversation(inbox.cid)
    assert inbox.request()['error'] == 'archived'
    inbox.catalog.archive_conversation(inbox.cid, False)
    assert inbox.request()['delivery'] == 'held'


@pytest.mark.parametrize('state', ['pending', 'sending', 'acknowledged', 'unknown', 'cancelled'])
def test_archived_inbox_still_answers_duplicate_and_status(inbox, state):
    first = inbox.request()
    with inbox.catalog.lock, inbox.catalog.db:
        inbox.catalog.db.execute('UPDATE request_queue_v1 SET state=? WHERE id=?', (state, first['id']))
    inbox.catalog.archive_conversation(inbox.cid)
    retry = inbox.request(text='different payload', image={'ignored': True})
    assert retry['ok'] and retry['duplicate'] and retry['id'] == first['id']
    assert retry['state'] == state
    assert inbox.request(op='status', id=first['id']) == {'ok': True, 'id': first['id'], 'state': state}
    assert inbox.request(key='new')['error'] == 'archived'
    assert len(inbox.queue.rows(inbox.cid)) == 1


def test_corrupt_main_binding_is_refused_early(inbox):
    with inbox.catalog.db:
        inbox.catalog.db.execute("UPDATE local_inboxes_v1 SET conversation_id='main'")
    assert inbox.request()['error'] == 'bad_request'
    assert not inbox.queue.rows('main')


def test_hourly_limit_survives_restart_and_window_expires(inbox):
    for index in range(30):
        assert inbox.request(key=str(index))['ok']
    # Remove the instance's in-memory accounting: only durable evidence remains.
    inbox.registry = InboxRegistry(inbox.catalog, clock=lambda: inbox.clock[0])
    payload = dict(v=1, op='submit', inbox='Cards', secret=inbox.secret, key='next', text='work')
    call = lambda: handle(inbox.registry, inbox.queue, inbox.catalog, json.dumps(payload).encode() + b'\n')
    assert call()['error'] == 'rate_limited'
    assert inbox.request(key='0')['duplicate']
    inbox.clock[0] += 3601
    assert call()['ok']


def test_log_bounded_and_trimming_cannot_renew_quota(inbox):
    for index in range(30):
        inbox.request(key=str(index))
    for _ in range(MAX_LOG_ROWS + 1):
        inbox.registry.log(inbox.row['id'], 'disabled')
    assert len(inbox.catalog.rows('SELECT * FROM local_inbox_log_v1')) == MAX_LOG_ROWS
    assert inbox.request(key='another')['error'] == 'rate_limited'


def test_queue_cap_and_duplicate_when_full(inbox):
    first = inbox.request()
    for index in range(99):
        inbox.queue.add(inbox.cid, str(index), resume=False)
    assert inbox.request(key='next')['error'] == 'queue_full'
    assert inbox.request()['id'] == first['id']
    assert len(inbox.queue.rows(inbox.cid)) == 100


def test_inbox_admits_at_89_refuses_at_90_and_reserves_ten_slots(inbox):
    for index in range(89):
        inbox.queue.add(inbox.cid, str(index), resume=False)
    accepted = inbox.request()
    assert accepted['ok'] and len(inbox.queue.rows(inbox.cid)) == 90
    assert inbox.request(key='next')['error'] == 'queue_full'
    assert inbox.request()['id'] == accepted['id']
    for index in range(9):
        inbox.queue.add(inbox.cid, 'owner ' + str(index))
    inbox.queue.add(inbox.cid, 'finish-line', automatic_run='run', automatic_request='finish')
    assert len(inbox.queue.rows(inbox.cid)) == 100
    with pytest.raises(ValueError, match='100 pending'):
        inbox.queue.add(inbox.cid, 'over capacity')


@pytest.mark.parametrize('format,mime', [('PNG', 'image/png'), ('JPEG', 'image/jpeg')])
def test_image_bytes_are_stored_without_changes(inbox, format, mime):
    raw = image_bytes(format)
    reply = inbox.request(image={'mime': mime, 'base64': base64.b64encode(raw).decode()})
    assert reply['ok']
    stored = inbox.catalog.rows('SELECT image,mime_type FROM request_queue_v1')[0]
    assert bytes(stored['image']) == raw and stored['mime_type'] == mime


@pytest.mark.parametrize('kind', ['mime', 'truncated', 'oversize', 'base64', 'path', 'type', 'missing'])
def test_bad_images_are_safely_rejected(inbox, kind):
    raw = image_bytes()
    mime = 'image/png'
    if kind == 'mime':
        mime = 'image/jpeg'
    elif kind == 'truncated':
        raw = raw[:30]
    elif kind == 'oversize':
        raw += b'x' * (MAX_IMAGE_BYTES + 1 - len(raw))
    image = {'mime': mime, 'base64': base64.b64encode(raw).decode()}
    if kind == 'base64':
        image['base64'] = '!!!'
    elif kind == 'path':
        image['path'] = 'private-path'
    elif kind == 'type':
        image['base64'] = 42
    elif kind == 'missing':
        image.pop('mime')
    reply = inbox.request(image=image)
    assert reply['error'] == 'bad_image'
    assert 'private-path' not in json.dumps(reply)
    assert not inbox.queue.rows(inbox.cid)


@pytest.mark.parametrize('changes', [dict(v=2), dict(v=True), dict(key=None), dict(key=''),
    dict(key='a' * 129), dict(key='bad key'), dict(text=23), dict(path='private-path'),
    dict(resume=True), dict(automatic_run='run'), dict(conversation_id='main'), dict(op='resume')])
def test_strict_unknown_fields_types_and_keys(inbox, changes):
    assert inbox.request(**changes)['error'] == 'bad_request'
    assert not inbox.queue.rows(inbox.cid)


@pytest.mark.parametrize('raw', [b'{}', b'{}\n{}\n', b'[]\n', b'\xff\n',
                                    b'{"v":1,"v":1}\n', b'{"v":NaN}\n'])
def test_invalid_frames(inbox, raw):
    assert handle(inbox.registry, inbox.queue, inbox.catalog, raw)['error'] == 'bad_request'


def test_frame_and_utf8_text_limits(inbox):
    assert handle(inbox.registry, inbox.queue, inbox.catalog,
                  b'x' * (MAX_FRAME_BYTES + 1))['error'] == 'too_large'
    assert inbox.request(text='x' * MAX_TEXT_BYTES)['ok']
    assert inbox.request(key='larger', text='x' * (MAX_TEXT_BYTES + 1))['error'] == 'too_large'
    assert inbox.request(key='utf8', text='\u00e9' * (MAX_TEXT_BYTES // 2))['ok']
    assert inbox.request(key='utf8-large', text='\u00e9' * (MAX_TEXT_BYTES // 2 + 1))['error'] == 'too_large'


def test_exact_frame_boundary_key_boundary_and_missing_key(inbox):
    data = dict(v=1, op='submit', inbox='Cards', secret=inbox.secret, key='k' * 128, text='work')
    encoded = json.dumps(data).encode()
    frame = encoded + b' ' * (MAX_FRAME_BYTES - len(encoded) - 1) + b'\n'
    assert len(frame) == MAX_FRAME_BYTES
    assert handle(inbox.registry, inbox.queue, inbox.catalog, frame)['ok']
    del data['key']
    assert handle(inbox.registry, inbox.queue, inbox.catalog,
                  json.dumps(data).encode() + b'\n')['error'] == 'bad_request'


def test_registry_reopen_uses_durable_hourly_log(inbox, tmp_path):
    for index in range(30):
        inbox.request(key=str(index))
    reopened = Catalog(tmp_path)
    try:
        registry = InboxRegistry(reopened)
        queue = RequestQueue(reopened)
        data = dict(v=1, op='submit', inbox='Cards', secret=inbox.secret, key='new', text='work')
        reply = handle(registry, queue, reopened, json.dumps(data).encode() + b'\n')
        assert reply['error'] == 'rate_limited'
        assert queue.claim(inbox.cid) is None
    finally:
        reopened.close()


def test_status_never_reads_other_inbox_or_owner_requests(inbox):
    own = inbox.request()
    cid = inbox.catalog.create_conversation('Other')['id']
    other, secret = inbox.registry.create('Other', cid)
    identifier = inbox.queue.add(cid, 'other', automatic_request='inbox:' + other['id'] + ':x')
    manual = inbox.queue.add(inbox.cid, 'manual', resume=False)
    for request_id in (identifier, manual, 'missing'):
        assert inbox.request(op='status', id=request_id)['error'] == 'not_found'
    assert inbox.request(op='status', id=own['id'])['ok']


def test_schema_five_fixture_migrates_without_changing_records(tmp_path):
    with sqlite3.connect(tmp_path / 'harness.sqlite') as db:
        db.executescript('''
            CREATE TABLE conversations(id TEXT PRIMARY KEY,project_id TEXT,title TEXT,
                remote_id TEXT,created REAL,plan TEXT DEFAULT '',goal TEXT DEFAULT '',
                goal_state TEXT DEFAULT 'idle',archived INTEGER NOT NULL DEFAULT 0);
            INSERT INTO conversations(id,title,created) VALUES('main','Main Muse chat',1);
            INSERT INTO conversations(id,title,created,plan) VALUES('old','Retained',2,'keep plan');
            CREATE TABLE request_queue_v1(id TEXT PRIMARY KEY,conversation_id TEXT NOT NULL,
                text TEXT NOT NULL,state TEXT NOT NULL,created REAL NOT NULL,updated REAL NOT NULL,
                mime_type TEXT,filename TEXT,image BLOB,run_id TEXT,automatic_run TEXT,automatic_request TEXT);
            INSERT INTO request_queue_v1(id,conversation_id,text,state,created,updated)
                VALUES('queued','old','keep request','pending',2,2);
            PRAGMA user_version=5;
        ''')
        before = db.execute('SELECT * FROM conversations ORDER BY id').fetchall()
        queued = db.execute('SELECT * FROM request_queue_v1').fetchall()
    catalog = Catalog(tmp_path)
    try:
        assert catalog.db.execute('PRAGMA user_version').fetchone()[0] == 6
        assert [tuple(row) for row in catalog.db.execute('SELECT * FROM conversations ORDER BY id')] == before
        assert [tuple(row) for row in catalog.db.execute('SELECT * FROM request_queue_v1')] == queued
        assert catalog.rows('SELECT * FROM local_inboxes_v1') == []
        assert catalog.rows('SELECT * FROM local_inbox_log_v1') == []
        assert catalog.rows('SELECT * FROM local_inbox_state_v1') == [{'id': 1, 'locked_until': 0}]
    finally:
        catalog.close()


def test_internal_failure_has_no_exception_details(inbox, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError(inbox.secret + ' private request body')
    monkeypatch.setattr(inbox.queue, 'add', fail)
    assert inbox.request()['error'] == 'internal'


def test_overview_counts_inbox_held_rows_like_owner_rows(inbox):
    from musebridge.overview_ui import work_rows
    # The overview also reads the normal job-links table installed by JobManager.
    with inbox.catalog.db:
        inbox.catalog.db.execute('CREATE TABLE job_links(conversation_id TEXT,job_id TEXT)')
    inbox.request()
    worker = SimpleNamespace(catalog=inbox.catalog, queue=inbox.queue,
                             router=SimpleNamespace(jobs=SimpleNamespace(states=lambda _: {})))
    row = next(row for row in work_rows(worker) if row['id'] == inbox.cid)
    assert row['queued'] == 1 and row['queue_mode'] == 'Held'
