import os

os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication

from musebridge.app import Window, Worker
from musebridge.command_palette import CommandPalette, execute_slash_command, list_workspace_files
from musebridge.presentation import build_style
from musebridge.remote_mode import get_remote_mode
from musebridge.storage import Store


def _app():
    return QApplication.instance() or QApplication([])


def test_theme_switching_and_stylesheets(tmp_path):
    _app()
    assert '#13151c' in build_style('dark')
    assert '#ffffff' in build_style('light')
    w = Window(Worker(Store(tmp_path)))
    try:
        assert w.ui_theme == 'light'
        w.toggle_theme()
        assert w.ui_theme == 'dark'
        assert w.dark_mode_action.isChecked()
        assert w.worker.catalog.preference('ui_theme') == 'dark'
        w.apply_theme('light')
        assert w.ui_theme == 'light'
        assert not w.dark_mode_action.isChecked()
    finally:
        w.close()


def test_code_copy_link_and_inline_tool_card(tmp_path):
    _app()
    proj = tmp_path / 'proj'
    proj.mkdir()
    (proj / 'app.py').write_text('print(1)\n', encoding='utf-8')
    w = Window(Worker(Store(tmp_path)))
    try:
        project = w.worker.catalog.create_project('UX', proj)
        chat = w.worker.catalog.create_conversation('Feature', project['id'])
        w.refresh_conversations(chat['id'])
        w.switch_conversation()

        run_id = w.worker.router.execution.begin_run(chat['id'], 'remote')
        res = w.worker.router.call('file.read', {'conversation_id': chat['id'], 'path': 'app.py', 'run_id': run_id}, remote=True)
        assert res['ok']

        w.show_message('m-1', 'Muse', 'Here is code:\n\n```python\nanswer = 42\n```')
        w.render_messages(force_scroll=True)
        html_out = w.chat.toHtml()
        assert 'muse-copy:0' in html_out
        assert 'file.read' in html_out
        assert 'muse-tab:changes' in html_out

        w.open_chat_link(QUrl('muse-copy:0'))
        assert 'answer = 42' in QApplication.clipboard().text()

        w.open_chat_link(QUrl('muse-tab:changes'))
        assert w.tabs.currentIndex() == 3
    finally:
        w.close()


def test_inspector_drawer_and_slash_commands_and_mentions(tmp_path):
    _app()
    proj = tmp_path / 'proj'
    proj.mkdir()
    (proj / 'hello_world.py').write_text('x = 1\n', encoding='utf-8')
    (proj / 'README.md').write_text('# Demo\n', encoding='utf-8')

    w = Window(Worker(Store(tmp_path)))
    try:
        project = w.worker.catalog.create_project('Mentions', proj)
        chat = w.worker.catalog.create_conversation('Coding', project['id'])
        w.refresh_conversations(chat['id'])
        w.switch_conversation()

        # Inspector toggles and populates runs/tools.
        assert w.inspector.isHidden()
        run_id = w.worker.router.execution.begin_run(chat['id'], 'remote')
        w.worker.router.call('file.read', {'conversation_id': chat['id'], 'path': 'README.md', 'run_id': run_id}, remote=True)
        assert execute_slash_command(w, '/inspector')
        assert not w.inspector.isHidden()
        assert w.inspector_tools.topLevelItemCount() >= 1

        # Slash commands handle theme and remote mode locally.
        assert execute_slash_command(w, '/theme dark')
        assert w.ui_theme == 'dark'
        assert execute_slash_command(w, '/remote project')
        assert get_remote_mode(w.worker.catalog)['enabled'] is True
        assert get_remote_mode(w.worker.catalog)['profile'] == 'project'

        # @file mentions discover workspace files cleanly.
        files = list_workspace_files(proj)
        assert 'hello_world.py' in files and 'README.md' in files
        w.input.setPlainText('Check @hello')
        cursor = w.input.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        w.input.setTextCursor(cursor)
        w.input.completer.update_suggestions()
        assert not w.input.completer.popup.isHidden()
        assert w.input.completer.popup.count() >= 1
        assert 'hello_world.py' in w.input.completer.popup.item(0).text()

        # Command Palette filters commands and conversations.
        palette = CommandPalette(w)
        palette._refresh('inspector')
        assert palette.results.count() >= 1
        palette.close()
    finally:
        w.close()
