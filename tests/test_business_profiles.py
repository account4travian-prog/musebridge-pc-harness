"""MB-44 profile install/remove and MB-45 auto-run policy (CardAssistant plan module 14). Fakes for the router and
the configure command; real Catalog, RequestQueue and InboxRegistry on a temporary folder. No Muse, no network."""
import json
import time
from types import SimpleNamespace

import pytest

from musebridge import auto_run, profiles
from musebridge.catalog import Catalog
from musebridge.local_inbox import InboxRegistry
from musebridge.request_queue import RequestQueue


def make_runs(catalog):
    with catalog.lock, catalog.db:
        catalog.db.execute('''CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,conversation_id TEXT NOT NULL,
            project_id TEXT,origin TEXT NOT NULL,state TEXT NOT NULL,created REAL NOT NULL,finished REAL)''')
        catalog.db.execute('''CREATE TABLE IF NOT EXISTS mcp_servers_v1(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,
            name TEXT NOT NULL,command TEXT NOT NULL,args_json TEXT NOT NULL,grants_json TEXT NOT NULL,
            enabled INTEGER NOT NULL)''')


class FakeMCP:
    def __init__(self, catalog):
        self.catalog, self.calls, self.stopped = catalog, [], []

    def configure_server(self, cid, name, command, args, grants=None, enabled=False, server_id=None):
        server_id = server_id or 'srv-%d' % len(self.calls)
        project = self.catalog.conversation(cid)['project_id']
        with self.catalog.lock, self.catalog.db:
            self.catalog.db.execute('INSERT OR REPLACE INTO mcp_servers_v1 VALUES(?,?,?,?,?,?,?)',
                                    (server_id, project, name, command, json.dumps(args), json.dumps(grants), 1))
        self.calls.append((name, command, args, grants, server_id))
        return server_id

    def stop_server(self, server_id):
        self.stopped.append(server_id)


@pytest.fixture
def worker(tmp_path):
    catalog = Catalog(tmp_path / 'store')
    make_runs(catalog)
    profiles_seen = {}
    router = SimpleNamespace(set_profile=lambda cid, p: profiles_seen.__setitem__(cid, p), mcp=FakeMCP(catalog))
    w = SimpleNamespace(catalog=catalog, queue=RequestQueue(catalog), inboxes=InboxRegistry(catalog), router=router,
                        store=SimpleNamespace(directory=tmp_path / 'store'), profiles_seen=profiles_seen)
    yield w
    catalog.close()


@pytest.fixture
def manifest(tmp_path):
    folder = tmp_path / 'profile'
    (folder / 'instructions').mkdir(parents=True)
    (folder / 'instructions' / 'business.md').write_text('Business rules.', encoding='utf-8')
    (folder / 'instructions' / 'jobs.md').write_text('Jobs rules.', encoding='utf-8')
    data = {'profile_version': 1, 'id': 'shop', 'name': 'Shop Assistant', 'version': '0.1',
            'tool_servers': [{'name': 'Shop', 'command': '{python}', 'args': ['{repo}/serve.py'],
                              'grants': {'status': 'read', 'answer': 'project_write'}}],
            'conversations': [{'key': 'business', 'title': 'Business', 'auto_run': False,
                               'instructions': 'instructions/business.md'},
                              {'key': 'jobs', 'title': 'Shop jobs', 'auto_run': True,
                               'instructions': 'instructions/jobs.md'}],
            'limits': {'auto_run_per_hour': 5, 'auto_run_per_day': 9, 'auto_run_failures_in_a_row': 3},
            'inbox': {'conversation': 'jobs', 'name': 'Shop jobs',
                      'configure': {'command': '{python}', 'args': ['configure', '--pipe', '{pipe}', '--inbox', '{inbox}'],
                                    'cwd': '{repo}'}}}
    (folder / 'manifest.json').write_text(json.dumps(data), encoding='utf-8')
    return profiles.load(folder / 'manifest.json')


def fake_run(seen):
    def run(argv, cwd, env, **kwargs):
        seen.append({'argv': argv, 'cwd': cwd, 'secret': env.get('MUSEBRIDGE_INBOX_SECRET')})
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    return run


def test_install_is_repeatable_and_keeps_the_secret_out_of_arguments(worker, manifest, tmp_path):
    seen = []
    made = profiles.install(worker, manifest, 'C:/py/python.exe', tmp_path, tmp_path / 'ws', run=fake_run(seen),
                            pipe='\\\\.\\pipe\\test')
    assert set(made['conversations']) == {'business', 'jobs'}
    assert worker.catalog.project(made['project_id'])['instructions'].count('Jobs rules.') == 1
    assert all(p == 'project' for p in worker.profiles_seen.values())
    assert worker.router.mcp.calls[0][1] == 'C:/py/python.exe'
    assert worker.router.mcp.calls[0][3] == {'status': 'read', 'answer': 'project_write'}
    assert len(seen) == 1 and seen[0]['secret'].startswith('mbi_')
    assert all(seen[0]['secret'] not in a for a in seen[0]['argv'])
    assert '\\\\.\\pipe\\test' in seen[0]['argv'] and 'Shop jobs' in seen[0]['argv']
    assert 'mbi_' not in json.dumps(made)
    jobs = made['conversations']['jobs']
    assert auto_run.settings(worker.catalog, jobs) == {'enabled': True, 'per_hour': 5, 'per_day': 9,
                                                       'failures_in_a_row': 3}
    assert auto_run.settings(worker.catalog, made['conversations']['business']) is None
    again = profiles.install(worker, manifest, 'C:/py/python.exe', tmp_path, tmp_path / 'ws', run=fake_run(seen))
    assert again == made
    assert len(seen) == 1                                     # the inbox is not remade, so no new secret
    assert len(worker.catalog.projects()) == 1
    assert len([c for c in worker.catalog.conversations() if c['project_id'] == made['project_id']]) == 2


def test_remove_takes_only_what_the_profile_made(worker, manifest, tmp_path):
    other = worker.catalog.create_conversation('Unrelated')['id']
    made = profiles.install(worker, manifest, 'C:/py/python.exe', tmp_path, tmp_path / 'ws', run=fake_run([]),
                            pipe='p')
    assert profiles.remove(worker, manifest)
    assert worker.inboxes.list() == []
    assert worker.catalog.rows('SELECT * FROM mcp_servers_v1') == []
    for cid in made['conversations'].values():
        assert worker.catalog.conversation(cid)['archived'] == 1
        assert auto_run.settings(worker.catalog, cid) is None
    assert worker.catalog.conversation(other)['archived'] == 0
    assert profiles.record(worker.catalog, manifest) is None
    assert not profiles.remove(worker, manifest)


def test_auto_run_resumes_then_holds_at_caps_and_failures(worker):
    catalog, queue = worker.catalog, worker.queue
    cid = catalog.create_conversation('Jobs')['id']
    auto_run.set_auto_run(catalog, cid, True, per_hour=2, per_day=10, failures_in_a_row=3)
    queue.add(cid, 'job one', resume=False)
    assert cid in queue.held
    assert auto_run.tick(worker)[cid][0] == 'resume'
    assert cid in queue.enabled and cid not in queue.held
    now = time.time()
    for n in range(2):                                        # two sends acknowledged this hour: the cap
        identifier = queue.add(cid, f'sent {n}')
        entry = queue.claim(cid)
        queue.settle(cid, entry['id'], 'acknowledged', f'run{n}')
    action, reason = auto_run.tick(worker)[cid]
    assert action == 'wait' and 'last hour' in reason and cid in queue.held
    assert auto_run.tick(worker, clock=lambda: now + 3700)[cid][0] == 'resume'
    with catalog.lock, catalog.db:
        for n, state in enumerate(('failed', 'unknown', 'interrupted')):
            catalog.db.execute("INSERT INTO runs(id,conversation_id,origin,state,created) VALUES(?,?,'remote',?,?)", (f'r{n}', cid, state, now + n))
    action, reason = auto_run.tick(worker, clock=lambda: now + 3700)[cid]
    assert action == 'hold' and 'failed' in reason
    with catalog.lock, catalog.db:                            # a later success does not lift a failure pause
        catalog.db.execute("INSERT INTO runs(id,conversation_id,origin,state,created) VALUES('ok',?,'remote','remote_finished',?)", (cid, now + 9))
    assert auto_run.tick(worker, clock=lambda: now + 3700)[cid][0] == 'hold'
    auto_run.owner_resumed(catalog, cid)
    assert auto_run.tick(worker, clock=lambda: now + 3700)[cid][0] == 'resume'


def test_auto_run_never_resumes_over_an_unknown_request(worker):
    catalog, queue = worker.catalog, worker.queue
    cid = catalog.create_conversation('Jobs')['id']
    auto_run.set_auto_run(catalog, cid, True)
    queue.add(cid, 'ambiguous')
    entry = queue.claim(cid)
    queue.settle(cid, entry['id'], 'unknown')
    action, reason = auto_run.tick(worker)[cid]
    assert action == 'hold' and 'unknown' in reason and cid in queue.held


def test_auto_run_refuses_main_and_bad_limits(worker):
    with pytest.raises(ValueError):
        auto_run.set_auto_run(worker.catalog, 'main', True)
    cid = worker.catalog.create_conversation('Jobs')['id']
    with pytest.raises(ValueError):
        auto_run.set_auto_run(worker.catalog, cid, True, per_hour=0)
    assert auto_run.tick(worker) == {}                        # nothing is auto-run unless set


def test_check_ins_and_pages_are_recorded_and_removed(worker, manifest, tmp_path):
    from musebridge import check_ins, page_panel
    manifest['check_ins'] = [{'key': 'events', 'conversation': 'business', 'every_minutes': 30, 'from': '08:00',
                              'to': '22:00', 'per_day': 2, 'text': 'Check the events feed.'}]
    manifest['panels'] = [{'title': 'Panel', 'url': 'http://127.0.0.1:8799/panel'}]
    made = profiles.install(worker, manifest, 'C:/py/python.exe', tmp_path, tmp_path / 'ws', run=fake_run([]),
                            pipe='p')
    assert page_panel.panels(worker.catalog) == [{'profile': 'shop', 'title': 'Buying',
                                                  'url': 'http://127.0.0.1:8799/panel'}]
    business = made['conversations']['business']
    from datetime import datetime
    nine = datetime(2026, 11, 19, 9, 5).timestamp()
    assert check_ins.tick(worker, now=nine) == ['checkin:shop:events:2026-11-19T0900']
    assert check_ins.tick(worker, now=nine + 60) == []            # same slot, and a request is still pending
    entry = worker.queue.claim(business)
    worker.queue.settle(business, entry['id'], 'acknowledged', 'r1')
    assert check_ins.tick(worker, now=nine + 60) == []            # same slot never twice
    assert len(check_ins.tick(worker, now=nine + 1800)) == 1      # next slot
    entry = worker.queue.claim(business)
    worker.queue.settle(business, entry['id'], 'acknowledged', 'r2')
    assert check_ins.tick(worker, now=nine + 3600) == []          # per_day cap of 2 reached
    assert check_ins.tick(worker, now=datetime(2026, 11, 20, 23, 0).timestamp()) == []   # outside the window
    profiles.remove(worker, manifest)
    assert page_panel.panels(worker.catalog) == []
    assert check_ins.schedules(worker.catalog) == []


def test_outside_pages_are_refused(worker, manifest, tmp_path):
    from musebridge import page_panel
    for url in ('https://example.com/', 'http://192.0.2.5:8799/', 'data:text/html,hi', 'file:///C:/x',
                'http://user:pw@127.0.0.1/', 'javascript:alert(1)'):
        assert not page_panel.allowed(url), url
    assert page_panel.allowed('http://localhost:8703/') and page_panel.allowed('about:blank')
    manifest['panels'] = [{'title': 'Bad', 'url': 'https://example.com/'}]
    with pytest.raises(ValueError):
        profiles.install(worker, manifest, 'C:/py/python.exe', tmp_path, tmp_path / 'ws', run=fake_run([]), pipe='p')
