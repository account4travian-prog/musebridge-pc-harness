import json
import os
from pathlib import Path

os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from PySide6.QtWidgets import QApplication, QMainWindow

from musebridge.app import Worker
from musebridge.modern_ui.bridge import HarnessBridge
from musebridge.modern_ui.window import ASSETS_DIR, ModernWindow
from musebridge.storage import Store


def _app():
    return QApplication.instance() or QApplication([])


def test_modern_assets_present_and_wired():
    html = (ASSETS_DIR / 'index.html').read_text(encoding='utf-8')
    css = (ASSETS_DIR / 'styles.css').read_text(encoding='utf-8')
    js = (ASSETS_DIR / 'app.js').read_text(encoding='utf-8')
    assert 'qrc:///qtwebchannel/qwebchannel.js' in html
    assert 'data-theme="dark"' in html
    assert 'html[data-theme="dark"]' in css
    assert 'html[data-theme="light"]' in css
    assert 'bridge.getState' in js
    assert 'bridge.stateChanged' in js


def test_harness_bridge_unified_state_and_operations(tmp_path):
    _app()
    proj_dir = tmp_path / 'proj'
    proj_dir.mkdir()
    (proj_dir / 'main.py').write_text('print("hi")\n', encoding='utf-8')

    worker = Worker(Store(tmp_path))
    host = QMainWindow()
    bridge = HarnessBridge(host, worker)
    try:
        initial = json.loads(bridge.getState())
        assert initial['theme'] == 'dark'
        assert initial['current']['id'] == 'main'
        assert initial['current']['isMain'] is True
        assert initial['avatarUrl'].startswith('data:image/png;base64,')

        # Create project + conversation and switch cleanly.
        project = worker.catalog.create_project('ModernProj', proj_dir)
        conv = json.loads(bridge.newConversation(project['id']))
        assert conv['ok']
        cid = conv['conversation']['id']
        assert bridge.current_id == cid

        # Mode, Remote Mode, Draft, Queue, Plan, Workspace files.
        assert json.loads(bridge.setMode(cid, 'desktop'))['ok']
        assert json.loads(bridge.setRemoteMode(True, 'project', cid))['ok']
        assert json.loads(bridge.saveDraft(cid, 'draft text'))['ok']
        assert json.loads(bridge.queueMessage(cid, 'queued followup'))['ok']
        assert json.loads(bridge.holdQueue(cid))['ok']
        assert json.loads(bridge.resumeQueue(cid))['ok']
        assert json.loads(bridge.savePlan(cid, 'Ship UI', 'active', '- [x] Build'))['ok']
        files_res = json.loads(bridge.listWorkspaceFiles(cid, 'main'))
        assert files_res['ok'] and 'main.py' in files_res['files']

        # Link Android side-chat and verify it appears in sidebar.android.
        linked = json.loads(bridge.linkRemoteChat('android-modern-1', 'Phone Side Chat', ''))
        assert linked['ok']

        # Switch back to unified Main directly inside the same window.
        assert json.loads(bridge.selectConversation('main'))['ok']
        state = json.loads(bridge.getState())
        assert state['current']['id'] == 'main'
        assert state['remoteMode']['enabled'] is True
        assert any(c['id'] == linked['conversation']['id'] for c in state['sidebar']['android'])
        assert any(p['id'] == project['id'] for p in state['sidebar']['projects'])

        # File diff via tool call + rename/archive/restore + theme switch.
        run_id = worker.router.execution.begin_run(cid, 'remote')
        edit_res = worker.router.call(
            'file.write',
            {'conversation_id': cid, 'path': 'main.py', 'text': 'print("updated")\n', 'overwrite': True, 'run_id': run_id},
            remote=True,
        )
        assert edit_res['ok']
        diff_res = json.loads(bridge.getFileDiff(cid, run_id, 'main.py'))
        assert diff_res['ok'] and 'updated' in diff_res['diff']

        assert json.loads(bridge.renameConversation(cid, 'Renamed Chat'))['ok']
        assert json.loads(bridge.archiveConversation(cid))['ok']
        archived = json.loads(bridge.listArchived())
        assert any(a['id'] == cid for a in archived['archived'])
        assert json.loads(bridge.restoreConversation(cid))['ok']

        assert json.loads(bridge.setTheme('light'))['theme'] == 'light'
        assert worker.catalog.preference('ui_theme') == 'light'
    finally:
        bridge._poll_timer.stop()
        bridge._emit_timer.stop()
        host.close()
        worker.close()


def test_modern_window_instantiates_and_closes_cleanly(tmp_path):
    _app()
    w = ModernWindow(Worker(Store(tmp_path)))
    try:
        assert w.is_modern_ui is True
        assert w.bridge.current_id == 'main'
        w.open_conversation('main')
        w.apply_remote_mode(True, 'project', 'main')
        assert w.bridge.build_state()['remoteMode']['enabled'] is True
    finally:
        w.close()
