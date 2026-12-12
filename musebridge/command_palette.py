"""Command palette (Ctrl+P), composer slash commands, and @file mention completion."""
from __future__ import annotations

from pathlib import Path
import time

from PySide6.QtCore import Qt, QPoint
from PySide6.QtWidgets import (
    QDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout,
)

SLASH_COMMANDS = [
    ('/help', 'Show available slash commands', lambda w, arg: w.show_slash_help()),
    ('/remote', 'Set Remote Mode: /remote [off|read|project|desktop]', lambda w, arg: _cmd_remote(w, arg)),
    ('/theme', 'Switch light/dark theme: /theme [light|dark]', lambda w, arg: _cmd_theme(w, arg)),
    ('/inspector', 'Toggle side-by-side Inspector drawer', lambda w, arg: w.toggle_inspector()),
    ('/voice', 'Start or stop voice call in this chat', lambda w, arg: w.toggle_voice()),
    ('/stop', 'Stop local work and hold queues', lambda w, arg: w.worker.stop_work()),
    ('/resume', 'Resume local work', lambda w, arg: w.worker.resume_work()),
    ('/review', 'Open Run review / Changes tab', lambda w, arg: w.tabs.setCurrentIndex(3)),
    ('/terminal', 'Open Terminal tab', lambda w, arg: w.tabs.setCurrentIndex(6)),
    ('/handoff', 'Continue work in a handoff conversation', lambda w, arg: _cmd_handoff(w)),
    ('/worktree', 'Create an isolated Git worktree conversation', lambda w, arg: _cmd_worktree(w)),
    ('/link-chat', 'Link an Android/mobile side-chat by session_id', lambda w, arg: w.link_remote_chat_dialog()),
    ('/sync-chats', 'Sync remote Android side-chats from VM manifest', lambda w, arg: w.worker.sync_remote_chats()),
    ('/sync-avatar', 'Sync Atlas avatar and animations from VM', lambda w, arg: w.worker.sync_avatar()),
]

_FILE_CACHE: dict[str, tuple[float, list[str]]] = {}


def _cmd_remote(window, arg: str) -> None:
    token = arg.strip().lower()
    if not token:
        window.remote_mode_menu()
        return
    mapping = {
        'off': (False, None),
        'read': (True, 'read_only'),
        'read_only': (True, 'read_only'),
        'project': (True, 'project'),
        'desktop': (True, 'desktop'),
    }
    if token not in mapping:
        window.handle_activity('Usage: /remote [off|read|project|desktop]')
        return
    enabled, profile = mapping[token]
    window.apply_remote_mode(enabled, profile=profile)


def _cmd_theme(window, arg: str) -> None:
    token = arg.strip().lower()
    if token in ('light', 'dark'):
        window.apply_theme(token)
    else:
        window.toggle_theme()


def _cmd_handoff(window) -> None:
    from .project_ui import continue_new_chat
    continue_new_chat(window)


def _cmd_worktree(window) -> None:
    from .project_ui import isolated_worktree_dialog
    isolated_worktree_dialog(window)


def execute_slash_command(window, text: str) -> bool:
    """Execute a leading /command locally if recognized; return True when handled."""
    stripped = text.strip()
    if not stripped.startswith('/') or '\n' in stripped:
        return False
    parts = stripped.split(None, 1)
    cmd = parts[0].lower()
    arg = parts[1] if len(parts) > 1 else ''
    for name, _desc, handler in SLASH_COMMANDS:
        if cmd == name:
            handler(window, arg)
            return True
    return False


def list_workspace_files(root: str | Path, *, limit: int = 400, ttl_s: float = 5.0) -> list[str]:
    """Return bounded, gitignore-aware relative file paths for a workspace root."""
    key = str(root)
    now = time.monotonic()
    cached = _FILE_CACHE.get(key)
    if cached and now - cached[0] < ttl_s:
        return cached[1]
    from .workspace import Workspace
    from .workspace_index import _walk
    ws = Workspace(root)
    files: list[str] = []
    deadline = now + 1.2
    for target, is_dir, _level in _walk(ws, ws.root, depth=5, deadline=deadline):
        if is_dir:
            continue
        files.append(target.relative_to(ws.root).as_posix())
        if len(files) >= limit:
            break
    files.sort(key=str.casefold)
    _FILE_CACHE[key] = (now, files)
    return files


def _palette_entries(window) -> list[tuple[str, str, object]]:
    entries: list[tuple[str, str, object]] = [
        ('New conversation', 'Create a conversation in the current workspace (Ctrl+N)', window.new_conversation),
        ('Toggle Inspector drawer', 'Show or hide the side-by-side Inspector (Ctrl+I)', window.toggle_inspector),
        ('Toggle Dark / Light mode', 'Switch between Light and Dark harness themes (Ctrl+Shift+D)', window.toggle_theme),
        ('Remote Mode · Off', 'Require local MuseBridge requests for PC tools', lambda: window.apply_remote_mode(False)),
        ('Remote Mode · Project work', 'Allow Android/mobile Atlas requests to edit & run commands', lambda: window.apply_remote_mode(True, profile='project')),
        ('Remote Mode · Desktop control', 'Allow Android/mobile Atlas requests to control desktop windows', lambda: window.apply_remote_mode(True, profile='desktop')),
        ('Link Android side-chat…', 'Attach a mobile side-chat by session_id or VM manifest', window.link_remote_chat_dialog),
        ('Sync Android side-chats from VM', 'Discover mobile side-chats from ~/workspace/musebridge/side_chats.json', window.worker.sync_remote_chats),
        ('Sync Atlas avatar from VM', 'Pull updated Atlas avatar artwork from the paired VM', window.worker.sync_avatar),
        ('Toggle voice call', 'Start or hang up a voice conversation in this chat', window.toggle_voice),
        ('Stop Work / Resume Work', 'Toggle emergency pause across all conversations', window.toggle_work),
        ('Open Run review / Changes', 'Inspect diffs and command output', lambda: window.tabs.setCurrentIndex(3)),
        ('Open Terminal', 'Switch to interactive ConPTY terminal', lambda: window.tabs.setCurrentIndex(6)),
        ('Open All work overview', 'View activity across all conversations', lambda: window.tabs.setCurrentIndex(8)),
        ('Create isolated Git worktree…', 'Branch a fresh checkout and conversation', lambda: _cmd_worktree(window)),
        ('Continue in handoff chat…', 'Seed a new conversation with project summary', lambda: _cmd_handoff(window)),
    ]
    entries.append(('Switch to: Main · Atlas', 'Open floating Main Atlas conversation', lambda: window.open_conversation('main')))
    for conv in window.worker.catalog.conversations():
        if conv['id'] == 'main':
            continue
        cid = conv['id']
        ctx = window.worker.catalog.context(cid)
        proj = ctx['project']['name'] if ctx['project'] else 'Conversation'
        entries.append((f"Switch to: {conv['title']}", proj, lambda target=cid: window.open_conversation(target)))
    return entries


class CommandPalette(QDialog):
    """Searchable Ctrl+P quick launcher for commands and conversations."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle('Command Palette')
        self.resize(540, 380)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(8)
        self.query = QLineEdit()
        self.query.setPlaceholderText('Type a command or conversation name…')
        self.query.setAccessibleName('Command palette search')
        layout.addWidget(self.query)
        self.results = QListWidget()
        self.results.setObjectName('paletteList')
        self.results.setAccessibleName('Command palette results')
        layout.addWidget(self.results, 1)
        hint = QLabel('Enter to run · Esc to close')
        hint.setObjectName('footer')
        layout.addWidget(hint)
        self._entries = _palette_entries(window)
        self.query.textChanged.connect(self._refresh)
        self.query.returnPressed.connect(self._run_selected)
        self.results.itemActivated.connect(lambda _: self._run_selected())
        self.query.installEventFilter(self)
        self._refresh('')

    def _refresh(self, text: str) -> None:
        tokens = [tok for tok in text.strip().casefold().split() if tok]
        self.results.clear()
        for label, detail, callback in self._entries:
            hay = f'{label} {detail}'.casefold()
            if all(tok in hay for tok in tokens):
                item = QListWidgetItem(f'{label}  —  {detail}')
                item.setData(Qt.ItemDataRole.UserRole, callback)
                self.results.addItem(item)
        if self.results.count():
            self.results.setCurrentRow(0)

    def _run_selected(self) -> None:
        item = self.results.currentItem()
        if not item:
            return
        callback = item.data(Qt.ItemDataRole.UserRole)
        self.accept()
        if callable(callback):
            callback()

    def eventFilter(self, watched, event):
        from PySide6.QtCore import QEvent
        if watched is self.query and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Down:
                row = min(self.results.count() - 1, self.results.currentRow() + 1)
                if row >= 0:
                    self.results.setCurrentRow(row)
                return True
            if event.key() == Qt.Key.Key_Up:
                row = max(0, self.results.currentRow() - 1)
                self.results.setCurrentRow(row)
                return True
        return super().eventFilter(watched, event)


class ComposerCompleter:
    """Non-focus-stealing /command and @file completion popup attached to the composer."""

    def __init__(self, window, editor):
        self.window = window
        self.editor = editor
        self.popup = QListWidget(window)
        self.popup.setObjectName('paletteList')
        self.popup.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.popup.hide()
        self.popup.itemClicked.connect(self._apply_item)
        self._mode = None
        self._replace_start = 0
        self._replace_end = 0
        editor.textChanged.connect(self.update_suggestions)

    def _active_trigger(self) -> tuple[str, str, int, int] | None:
        text = self.editor.toPlainText()
        pos = self.editor.textCursor().position()
        if text.startswith('/') and '\n' not in text and pos == len(text):
            return ('slash', text[1:].casefold(), 0, len(text))
        prefix = text[:pos]
        at_idx = prefix.rfind('@')
        if at_idx >= 0 and (at_idx == 0 or prefix[at_idx - 1].isspace()):
            token = prefix[at_idx + 1:]
            if not any(ch.isspace() for ch in token):
                return ('file', token.casefold(), at_idx, pos)
        return None

    def update_suggestions(self) -> None:
        trigger = self._active_trigger()
        if trigger is None:
            self.popup.hide()
            self._mode = None
            return
        mode, query, start, end = trigger
        items: list[tuple[str, str]] = []
        if mode == 'slash':
            for cmd, desc, _ in SLASH_COMMANDS:
                if not query or query in cmd.casefold() or query in desc.casefold():
                    items.append((f'{cmd}  —  {desc}', cmd + ' '))
        else:
            project = self.window.worker.catalog.context(self.window.current_id)['project']
            if not project:
                self.popup.hide()
                return
            for rel in list_workspace_files(project['root']):
                if not query or query in rel.casefold():
                    items.append((f'@{rel}', f'@{rel} '))
                    if len(items) >= 12:
                        break
        if not items:
            self.popup.hide()
            return
        self._mode = mode
        self._replace_start = start
        self._replace_end = end
        self.popup.clear()
        for label, insert_text in items[:12]:
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, insert_text)
            self.popup.addItem(item)
        self.popup.setCurrentRow(0)
        self._reposition()
        self.popup.show()
        self.popup.raise_()

    def _reposition(self) -> None:
        frame = self.window.composer_frame
        top_left = frame.mapTo(self.window, QPoint(0, 0))
        height = min(220, max(44, self.popup.count() * 32 + 12))
        y = max(8, top_left.y() - height - 6)
        self.popup.setGeometry(top_left.x(), y, min(frame.width(), 560), height)

    def _apply_item(self, item: QListWidgetItem) -> None:
        insert_text = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(insert_text, str):
            return
        cursor = self.editor.textCursor()
        cursor.setPosition(self._replace_start)
        cursor.setPosition(self._replace_end, cursor.MoveMode.KeepAnchor)
        cursor.insertText(insert_text)
        self.editor.setTextCursor(cursor)
        self.popup.hide()

    def handle_key_press(self, event) -> bool:
        if self.popup.isHidden():
            return False
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.popup.hide()
            event.accept()
            return True
        if key == Qt.Key.Key_Down:
            row = min(self.popup.count() - 1, self.popup.currentRow() + 1)
            self.popup.setCurrentRow(row)
            event.accept()
            return True
        if key == Qt.Key.Key_Up:
            row = max(0, self.popup.currentRow() - 1)
            self.popup.setCurrentRow(row)
            event.accept()
            return True
        if key == Qt.Key.Key_Tab or (key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._mode == 'file'):
            item = self.popup.currentItem()
            if item:
                self._apply_item(item)
                event.accept()
                return True
        return False
