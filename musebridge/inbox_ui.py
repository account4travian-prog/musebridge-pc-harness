"""Owner-only local inbox controls; secrets never enter the Activity log."""

import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QApplication, QDialog, QVBoxLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QPlainTextEdit)

from .local_inbox import pipe_name


class InboxDialog(QDialog):
    def __init__(self, parent, registry, conversation_id, directory):
        super().__init__(parent)
        self.registry = registry
        self.cid = conversation_id
        self.secret = None
        self.error = None
        self.setWindowTitle('Local inbox')
        self.resize(640, 480)
        layout = QVBoxLayout(self)
        self.state = QLabel()
        self.state.setWordWrap(True)
        layout.addWidget(self.state)
        self.name = QLineEdit()
        self.name.setMaxLength(40)
        self.name.setPlaceholderText('Inbox name')
        self.name.setAccessibleName('Inbox name')
        self.name.textEdited.connect(self.clear_error)
        layout.addWidget(self.name)
        self.pipe = QLineEdit(pipe_name(directory))
        self.pipe.setReadOnly(True)
        self.pipe.setAccessibleName('Local inbox pipe name')
        layout.addWidget(self.pipe)
        copy_pipe = QPushButton('Copy pipe name')
        copy_pipe.clicked.connect(self.copy_pipe)
        layout.addWidget(copy_pipe)
        self.secret_view = QLineEdit()
        self.secret_view.setReadOnly(True)
        self.secret_view.setAccessibleName('New inbox secret')
        layout.addWidget(self.secret_view)
        row = QHBoxLayout()
        self.create_button = QPushButton('Create')
        self.create_button.clicked.connect(self.create)
        self.copy_secret = QPushButton('Copy secret')
        self.copy_secret.clicked.connect(self.copy)
        self.regenerate_button = QPushButton('Regenerate secret')
        self.regenerate_button.clicked.connect(self.regenerate)
        self.toggle_button = QPushButton('Disable')
        self.toggle_button.clicked.connect(self.toggle)
        self.delete_button = QPushButton('Delete')
        self.delete_button.clicked.connect(self.delete)
        for button in (self.create_button, self.copy_secret, self.regenerate_button,
                       self.toggle_button, self.delete_button):
            row.addWidget(button)
        layout.addLayout(row)
        self.history = QPlainTextEdit()
        self.history.setReadOnly(True)
        self.history.setAccessibleName('Recent inbox outcomes')
        layout.addWidget(self.history)
        done = QPushButton('Close')
        done.clicked.connect(self.accept)
        layout.addWidget(done)
        self.refresh()
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

    def refresh(self):
        rows = [row for row in self.registry.list() if row['conversation_id'] == self.cid]
        self.row = rows[0] if rows else None
        exists = self.row is not None
        self.name.setReadOnly(exists)
        if exists:
            self.name.setText(self.row['name'])
        self.create_button.setEnabled(not exists and self.cid != 'main')
        for button in (self.regenerate_button, self.toggle_button, self.delete_button):
            button.setEnabled(exists)
        self.copy_secret.setEnabled(bool(self.secret))
        self.secret_view.setText(self.secret or '')
        self.secret_view.setPlaceholderText('The secret cannot be shown again.' if exists else '')
        enabled = exists and self.row['enabled']
        self.toggle_button.setText('Disable' if enabled else 'Enable')
        self.state.setText(
            ('Local inbox enabled.' if enabled else 'Local inbox disabled.') if exists else
            'No local inbox exists. Create one to grant a local program access to this queue.')
        self.state.setText(self.error or
                           self.state.text() + ' Requests obey queue holds; restart requires Resume pending.')
        logs = self.registry.catalog.rows(
            'SELECT at,outcome FROM local_inbox_log_v1 WHERE inbox_id=? ORDER BY id DESC LIMIT 20',
            (self.row['id'],)) if exists else []
        self.history.setPlainText('\n'.join(
            time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(row['at'])) + '  ' + row['outcome']
            for row in logs))

    def changed(self):
        self.error = None
        self.refresh()
        try:
            self.registry.refresh()
        except OSError:
            self.error = 'The local inbox listener is unavailable. Disable and enable to retry.'
            self.state.setText(self.error)

    def clear_error(self, *_args):
        if self.error is not None:
            self.error = None
            self.refresh()

    def copy_pipe(self):
        self.clear_error()
        QApplication.clipboard().setText(self.pipe.text())

    def create(self):
        self.error = None
        try:
            _, self.secret = self.registry.create(self.name.text(), self.cid)
        except ValueError as exc:
            self.error = str(exc)
            self.state.setText(self.error)
            return
        self.changed()

    def copy(self):
        self.clear_error()
        if self.secret:
            QApplication.clipboard().setText(self.secret)

    def regenerate(self):
        self.clear_error()
        self.secret = self.registry.regenerate(self.row['id'])
        self.changed()

    def toggle(self):
        self.clear_error()
        self.registry.set_enabled(self.row['id'], not self.row['enabled'])
        self.changed()

    def delete(self):
        self.clear_error()
        self.registry.delete(self.row['id'])
        self.secret = None
        self.changed()

    def done(self, result):
        self.timer.stop()
        self.secret = None
        self.secret_view.clear()
        super().done(result)


def open_inbox(window):
    if window.current_id == 'main':
        return
    dialog = InboxDialog(window, window.worker.inboxes, window.current_id,
                         window.worker.store.directory)
    dialog.exec()
