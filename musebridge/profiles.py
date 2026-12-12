"""MB-44 business profiles: install, update or remove a profile from its manifest (CardAssistant plan module 14).

    python -m musebridge.profiles install <manifest.json> --python <exe> --repo <folder> --workspace <folder>
    python -m musebridge.profiles status  <manifest.json>
    python -m musebridge.profiles remove  <manifest.json>

MuseBridge must be closed (this takes its profile lock). Install is repeatable: a second install updates what the
first made and creates nothing new. Remove takes away only what the profile made (its conversations are archived,
its tool server and inbox are deleted); the rest of MuseBridge is left as it was. The record of what a profile made
is the preference `profile:<id>`. Nothing here knows about cards or eBay: the manifest says everything.

Manifest keys used: id, name, version, business, tool_servers[{name, command, args, grants}],
conversations[{key, title, auto_run, instructions}], limits{auto_run_per_hour, auto_run_per_day,
auto_run_failures_in_a_row}, inbox{conversation, name, configure{command, args, cwd}} (optional).
Placeholders: {python}, {repo}, {pipe}, {inbox}. An inbox secret is passed to the configure command only through the
MUSEBRIDGE_INBOX_SECRET environment variable and is never printed or stored here.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

PREFIX = 'profile:'


def _fill(text, values):
    for key, value in values.items():
        text = text.replace('{' + key + '}', str(value))
    return text


def load(path):
    path = Path(path)
    manifest = json.loads(path.read_text(encoding='utf-8'))
    if manifest.get('profile_version') != 1 or not manifest.get('id'):
        raise ValueError('This is not a version 1 profile manifest')
    manifest['_folder'] = str(path.parent)
    return manifest


def instructions(manifest):
    """Project instructions: each conversation's instructions file, under its title. Bounded by the catalog."""
    folder = Path(manifest['_folder'])
    parts = [f"Business profile: {manifest['name']} {manifest.get('version', '')}".strip()]
    for conversation in manifest.get('conversations', []):
        text = (folder / conversation['instructions']).read_text(encoding='utf-8').strip()
        parts.append(f"## In the \"{conversation['title']}\" chat\n\n{text}")
    joined = '\n\n'.join(parts)
    if len(joined) > 16000:
        raise ValueError('The profile instructions are over 16000 characters')
    return joined


def record(catalog, manifest):
    return catalog.preference(PREFIX + manifest['id'], default=None)


def _alive(catalog, table, identifier):
    return bool(identifier) and bool(catalog.rows(f'SELECT id FROM {table} WHERE id=?', (identifier,)))


def install(worker, manifest, python, repo, workspace, run=subprocess.run, pipe=None):
    """Create or update everything the manifest names. Returns the record (no secrets)."""
    from .auto_run import set_auto_run
    catalog = worker.catalog
    values = {'python': python, 'repo': Path(repo).as_posix()}
    workspace = Path(workspace)
    workspace.mkdir(parents=True, exist_ok=True)
    made = record(catalog, manifest) or {}
    text = instructions(manifest)
    if _alive(catalog, 'projects', made.get('project_id')):
        catalog.update_project(made['project_id'], text)
        project_id = made['project_id']
    else:
        project_id = catalog.create_project(manifest['name'], workspace, text)['id']
    conversations = dict(made.get('conversations') or {})
    for conversation in manifest.get('conversations', []):
        cid = conversations.get(conversation['key'])
        alive = cid and catalog.rows('SELECT id FROM conversations WHERE id=? AND archived=0', (cid,))
        if not alive:
            cid = catalog.create_conversation(conversation['title'], project_id)['id']
            conversations[conversation['key']] = cid
        else:
            catalog.rename_conversation(cid, conversation['title'])
        worker.router.set_profile(cid, 'project')
        limits = manifest.get('limits', {})
        if conversation.get('auto_run'):
            set_auto_run(catalog, cid, True, limits.get('auto_run_per_hour', 30), limits.get('auto_run_per_day', 120),
                         limits.get('auto_run_failures_in_a_row', 3))
        elif catalog.preference('auto_run:' + cid, default=None):
            set_auto_run(catalog, cid, False)
    first = next(iter(conversations.values()))
    servers = dict(made.get('servers') or {})
    for server in manifest.get('tool_servers', []):
        server_id = servers.get(server['name'])
        if not _alive(catalog, 'mcp_servers_v1', server_id):
            server_id = None
        servers[server['name']] = worker.router.mcp.configure_server(
            first, server['name'], _fill(server['command'], values), [_fill(a, values) for a in server.get('args', [])],
            grants=dict(server.get('grants') or {}), enabled=True, server_id=server_id)
    inbox_id = made.get('inbox_id')
    spec = manifest.get('inbox')
    if spec:
        cid = conversations[spec['conversation']]
        existing = [r for r in worker.inboxes.list() if r['id'] == inbox_id]
        if not existing:
            for row in worker.inboxes.list():          # an inbox for this chat made outside the record
                if row['conversation_id'] == cid or row['name'] == spec['name']:
                    worker.inboxes.delete(row['id'])
            row, secret = worker.inboxes.create(spec['name'], cid)
            inbox_id = row['id']
            configure = spec.get('configure')
            if configure:
                if pipe is None:
                    from .local_inbox import pipe_name
                    pipe = pipe_name(worker.store.directory)
                values.update(pipe=pipe, inbox=spec['name'])
                env = dict(os.environ, MUSEBRIDGE_INBOX_SECRET=secret)
                done = run([_fill(configure['command'], values)] + [_fill(a, values) for a in configure['args']],
                           cwd=_fill(configure.get('cwd', '{repo}'), values), env=env, capture_output=True,
                           text=True, timeout=60)
                if done.returncode:
                    raise RuntimeError('The profile inbox could not be configured in the business software')
            worker.inboxes.refresh()
    from .check_ins import KEY as CHECK_KEY, valid
    from .page_panel import KEY as PANEL_KEY, allowed
    check_ins = []
    for entry in manifest.get('check_ins', []):
        item = {k: entry.get(k) for k in ('key', 'every_minutes', 'from', 'to', 'per_day', 'text')}
        item['conversation_id'] = conversations.get(entry.get('conversation'))
        if not valid(item):
            raise ValueError(f"Check-in {entry.get('key')!r} is not valid")
        check_ins.append(item)
    catalog.preference(CHECK_KEY + manifest['id'], check_ins)
    pages = [{'title': p['title'], 'url': p['url']} for p in manifest.get('panels', []) if allowed(p.get('url'))]
    if len(pages) != len(manifest.get('panels', [])):
        raise ValueError('Every profile page must be a local address (127.0.0.1 or localhost)')
    catalog.preference(PANEL_KEY + manifest['id'], pages)
    made = {'id': manifest['id'], 'version': manifest.get('version'), 'project_id': project_id,
            'conversations': conversations, 'servers': servers, 'inbox_id': inbox_id}
    catalog.preference(PREFIX + manifest['id'], made)
    return made


def remove(worker, manifest):
    from .auto_run import set_auto_run
    catalog = worker.catalog
    made = record(catalog, manifest)
    if not made:
        return False
    if made.get('inbox_id') and any(r['id'] == made['inbox_id'] for r in worker.inboxes.list()):
        worker.inboxes.delete(made['inbox_id'])
    for server_id in (made.get('servers') or {}).values():
        if _alive(catalog, 'mcp_servers_v1', server_id):
            worker.router.mcp.stop_server(server_id)
            with catalog.lock, catalog.db:
                catalog.db.execute('DELETE FROM mcp_servers_v1 WHERE id=?', (server_id,))
    for cid in (made.get('conversations') or {}).values():
        try:
            if catalog.preference('auto_run:' + cid, default=None):
                set_auto_run(catalog, cid, False)
            catalog.archive_conversation(cid, True)
        except ValueError:
            pass
    with catalog.lock, catalog.db:
        for prefix in (PREFIX, 'check_ins:', 'panels:'):
            catalog.db.execute('DELETE FROM preferences WHERE key=?', (prefix + manifest['id'],))
    return True


def _open_worker():
    from PySide6.QtCore import QLockFile
    from PySide6.QtWidgets import QApplication
    from .app import Worker
    from .storage import Store
    app = QApplication.instance() or QApplication([])
    store = Store()
    lock = QLockFile(str(store.directory / 'application.lock'))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        raise SystemExit('Close MuseBridge first: installing a profile needs it closed.')
    worker = Worker(store)
    worker.profile_lock, worker.qt_app = lock, app
    return worker


def _close_worker(worker):
    try:
        worker.close()
    finally:
        worker.profile_lock.unlock()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Install, update or remove a MuseBridge business profile')
    parser.add_argument('action', choices=('install', 'status', 'remove'))
    parser.add_argument('manifest')
    parser.add_argument('--python', default=sys.executable)
    parser.add_argument('--repo')
    parser.add_argument('--workspace')
    args = parser.parse_args(argv)
    manifest = load(args.manifest)
    worker = _open_worker()
    try:
        if args.action == 'install':
            if not args.repo or not args.workspace:
                raise SystemExit('install needs --repo and --workspace')
            made = install(worker, manifest, args.python, args.repo, args.workspace)
            print(json.dumps({'installed': manifest['id'], **made}))
        elif args.action == 'status':
            print(json.dumps(record(worker.catalog, manifest) or {'installed': False}))
        else:
            print(json.dumps({'removed': remove(worker, manifest)}))
    finally:
        _close_worker(worker)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
