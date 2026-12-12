import os

os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from PySide6.QtWidgets import QApplication

from musebridge.app import Window, Worker
from musebridge.catalog import Catalog
from musebridge.remote_mode import effective_profile, get_remote_mode, set_remote_mode
from musebridge.storage import Store
from musebridge.tool_surface import select_packs
from musebridge.tooling import ToolRouter


def _app():
    return QApplication.instance() or QApplication([])


def test_remote_mode_off_keeps_strict_binding(tmp_path):
    catalog = Catalog(tmp_path)
    router = ToolRouter(catalog, tmp_path)
    try:
        project = catalog.create_project('Demo', tmp_path / 'proj' if False else (tmp_path / 'proj').mkdir() or (tmp_path / 'proj'))
        chat = catalog.create_conversation('Phone chat', project['id'])

        # Omitted conversation_id with zero active runs fails with ambiguous_conversation.
        res1 = router.call('file.list', {}, remote=True)
        assert not res1['ok']
        assert res1['error']['code'] == 'ambiguous_conversation'

        # Mutating call on explicit conversation with no active local run fails with no_active_run.
        res2 = router.call('file.write', {'conversation_id': chat['id'], 'path': 'a.txt', 'text': 'hi'}, remote=True)
        assert not res2['ok']
        assert res2['error']['code'] == 'no_active_run'
    finally:
        router.close()
        catalog.close()


def test_remote_mode_on_binds_target_and_enforces_profiles(tmp_path):
    proj = tmp_path / 'proj'
    proj.mkdir()
    catalog = Catalog(tmp_path)
    router = ToolRouter(catalog, tmp_path)
    try:
        project = catalog.create_project('Workspace', proj)
        chat = catalog.create_conversation('Android Task', project['id'])
        router.set_profile(chat['id'], 'read_only')

        # Enable Remote Mode targeting chat at read_only: writes must still be refused.
        router.set_remote_mode(enabled=True, profile='read_only', conversation_id=chat['id'])
        assert get_remote_mode(catalog) == {'enabled': True, 'profile': 'read_only', 'conversation_id': chat['id']}
        read_res = router.call('file.list', {}, remote=True)
        assert read_res['ok']

        blocked = router.call('file.write', {'path': 'note.txt', 'text': 'hello'}, remote=True)
        assert not blocked['ok']
        assert 'Read only' in blocked['error']['message']

        # Raise Remote Mode to project: omitted conversation_id binds to chat and admits write in a remote run.
        router.set_remote_mode(enabled=True, profile='project', conversation_id=chat['id'])
        assert effective_profile(catalog, chat['id'], 'read_only') == 'project'
        write_res = router.call('file.write', {'path': 'note.txt', 'text': 'hello\n'}, remote=True)
        assert write_res['ok'], write_res
        assert (proj / 'note.txt').read_text(encoding='utf-8') == 'hello\n'

        runs = router.execution.runs(chat['id'])
        assert runs and runs[0]['origin'] == 'remote' and runs[0]['state'] == 'acknowledged'

        # Desktop tools are still refused under project profile.
        desk_blocked = router.call('desktop.windows', {}, remote=True)
        assert not desk_blocked['ok']
        assert 'Desktop control' in desk_blocked['error']['message']

        # Raising Remote Mode to desktop exposes desktop pack and passes check.
        router.set_remote_mode(enabled=True, profile='desktop', conversation_id=chat['id'])
        assert 'desktop' in select_packs(catalog)
        router.execution.check(chat['id'], 'desktop.act', remote_override=True)

        # Stop Work immediately revokes Remote Mode mutations even while enabled.
        router.paused = True
        paused_res = router.call('file.write', {'path': 'b.txt', 'text': 'x'}, remote=True)
        assert not paused_res['ok']
        assert 'paused' in paused_res['error']['message'].lower()
    finally:
        router.close()
        catalog.close()


def test_remote_mode_header_button_updates_in_shell(tmp_path):
    _app()
    proj = tmp_path / 'proj'
    proj.mkdir()
    w = Window(Worker(Store(tmp_path)))
    try:
        assert w.remote_button.text() == 'Remote: Off'
        assert not w.remote_button.property('remoteActive')

        project = w.worker.catalog.create_project('App', proj)
        chat = w.worker.catalog.create_conversation('Android', project['id'])
        w.apply_remote_mode(True, profile='desktop', conversation_id=chat['id'])

        assert w.remote_button.text() == 'Remote: Desktop'
        assert w.remote_button.property('remoteActive') is True
        assert get_remote_mode(w.worker.catalog) == {
            'enabled': True,
            'profile': 'desktop',
            'conversation_id': chat['id'],
        }

        w.apply_remote_mode(False)
        assert w.remote_button.text() == 'Remote: Off'
        assert not w.remote_button.property('remoteActive')
    finally:
        w.close()
