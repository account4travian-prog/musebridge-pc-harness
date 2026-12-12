"""Modern QWebEngineView main window with strict local-only asset sandboxing."""
from __future__ import annotations

import ctypes
from pathlib import Path
import sys

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import (
    QWebEnginePage, QWebEngineProfile, QWebEngineSettings, QWebEngineUrlRequestInterceptor,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QMainWindow,
)
from serial.tools.list_ports import comports

from .bridge import HarnessBridge

ASSETS_DIR = (Path(__file__).resolve().parent / 'assets').resolve()


def _set_win11_dark_titlebar(window: QMainWindow, dark: bool) -> None:
    if sys.platform != 'win32':
        return
    try:
        hwnd = int(window.winId())
        value = ctypes.c_int(1 if dark else 0)
        dwmapi = ctypes.windll.dwmapi
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20 (Windows 11 / 10 20H1+)
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
    except Exception:
        pass


class _ActivityShim:
    def __init__(self, bridge: HarnessBridge):
        self._bridge = bridge

    def setText(self, text: str) -> None:
        self._bridge._on_activity(text)
        self._bridge._push_toast(text, 'info')


class _TabsShim:
    def __init__(self, window: 'ModernWindow'):
        self._window = window

    def setCurrentIndex(self, index: int) -> None:
        self._window.bridge.schedule_emit()


class _LocalAssetInterceptor(QWebEngineUrlRequestInterceptor):
    """Block all external network requests from the modern UI Chromium view."""

    def __init__(self, assets_dir: Path, parent=None):
        super().__init__(parent)
        self._assets_dir = assets_dir.resolve()

    def interceptRequest(self, info) -> None:
        url = info.requestUrl()
        scheme = url.scheme().lower()
        if scheme in ('qrc', 'data', 'blob', 'about'):
            return
        if scheme == 'file':
            try:
                target = Path(url.toLocalFile()).resolve()
                if target == self._assets_dir or self._assets_dir in target.parents:
                    return
            except OSError:
                pass
        info.block(True)


class _ModernPage(QWebEnginePage):
    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        scheme = url.scheme().lower()
        if scheme in ('http', 'https'):
            QDesktopServices.openUrl(url)
            return False
        if scheme in ('qrc', 'about', 'data', 'blob'):
            return True
        if scheme == 'file':
            try:
                target = Path(url.toLocalFile()).resolve()
                return target == ASSETS_DIR or ASSETS_DIR in target.parents
            except OSError:
                return False
        return False

    def createWindow(self, kind):
        return None


class ModernWindow(QMainWindow):
    """Unified single-window MuseBridge interface rendered via QtWebEngine + QWebChannel."""

    is_modern_ui = True

    def __init__(self, worker=None):
        super().__init__()
        from ..app import Worker
        self.worker = worker or Worker()
        self._closed = False
        self.setWindowTitle('MuseBridge')
        self.resize(1360, 880)
        self.setMinimumSize(940, 620)

        self.bridge = HarnessBridge(self, self.worker)
        self.activity = _ActivityShim(self.bridge)
        self.tabs = _TabsShim(self)

        self._profile = QWebEngineProfile('MuseBridgeModernUI', self)
        self._profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
        self._profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
        self._interceptor = _LocalAssetInterceptor(ASSETS_DIR, self._profile)
        self._profile.setUrlRequestInterceptor(self._interceptor)

        self.web = QWebEngineView(self)
        self.page = _ModernPage(self._profile, self.web)
        self.page.setBackgroundColor(QColor('#0d0f14' if self.bridge.ui_theme == 'dark' else '#fafaf9'))
        settings = self.page.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)

        self.channel = QWebChannel(self.page)
        self.channel.registerObject('bridge', self.bridge)
        self.page.setWebChannel(self.channel)
        self.web.setPage(self.page)
        self.setCentralWidget(self.web)
        self.web.load(QUrl.fromLocalFile(str(ASSETS_DIR / 'index.html')))

        geometry = self.worker.catalog.preference('window_geometry')
        if geometry:
            try:
                self.restoreGeometry(bytes.fromhex(geometry))
            except ValueError:
                pass

        from ..companion import AtlasCompanion
        self.companion = AtlasCompanion(self)
        self.apply_native_theme(self.bridge.ui_theme)

    @property
    def current_id(self) -> str:
        return self.bridge.current_id

    @current_id.setter
    def current_id(self, value: str) -> None:
        self.bridge.current_id = value

    def apply_native_theme(self, theme: str) -> None:
        dark = theme != 'light'
        _set_win11_dark_titlebar(self, dark)
        self.page.setBackgroundColor(QColor('#0d0f14' if dark else '#fafaf9'))

    def open_conversation(self, cid: str) -> None:
        self.bridge.selectConversation(cid)

    def refresh_conversations(self, selected: str | None = None) -> None:
        if selected:
            self.bridge.current_id = selected
        self.bridge.schedule_emit()

    def switch_conversation(self, *unused) -> None:
        self.bridge.schedule_emit()

    def load_header(self) -> None:
        self.bridge.schedule_emit()

    def save_draft(self) -> bool:
        return True

    @property
    def plan_dirty(self) -> bool:
        return False

    def show_companion(self) -> None:
        if hasattr(self, 'companion'):
            self.companion.present(explicit=True)

    def apply_remote_mode(self, enabled, profile=None, conversation_id=None) -> None:
        self.bridge.setRemoteMode(bool(enabled), profile or '', conversation_id or '')

    def open_power_dialog(self, kind: str) -> None:
        """Open any existing local administration dialog cleanly on top of ModernWindow."""
        if kind == 'pair':
            self._pair_dialog()
        elif kind == 'teach':
            from ..teach_ui import show_teach
            show_teach(self)
        elif kind == 'packs':
            from ..pack_settings import show_tool_packs
            show_tool_packs(self)
        elif kind == 'hooks':
            from ..project_ui import hooks_dialog
            hooks_dialog(self)
        elif kind == 'mcp':
            from ..project_ui import mcp_dialog
            mcp_dialog(self)
        elif kind == 'vision':
            from ..project_ui import vision_dialog
            vision_dialog(self)
        elif kind == 'inbox':
            from ..inbox_ui import open_inbox
            open_inbox(self)
        elif kind == 'edit_checks':
            from ..edit_check_settings import show_edit_check_settings
            show_edit_check_settings(self)
        elif kind == 'finish_line':
            from ..finish_check_settings import show_finish_check_settings
            show_finish_check_settings(self)
        elif kind == 'continuity':
            from ..project_ui import notes_dialog
            notes_dialog(self)
        elif kind == 'git':
            from ..project_ui import git_dialog
            git_dialog(self)
        elif kind == 'owner_checks':
            from ..acceptance_ui import show_owner_checks
            show_owner_checks(self)

    def _pair_dialog(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle('Pair this PC with Muse')
        form = QFormLayout(dialog)
        hint = QLabel(
            'Connect the flashed ESP32 through its USB-UART socket.\n'
            'In the Muse phone app: Devices → Developer mode → Add Device.\n'
            'Pairing follows the SDK’s phone-confirmation policy.'
        )
        form.addRow(hint)
        ports = QComboBox()
        for port in comports():
            ports.addItem(port.device + ' — ' + port.description, port.device)
        form.addRow('Board port', ports)
        token = QLineEdit()
        token.setEchoMode(QLineEdit.EchoMode.Password)
        token.setPlaceholderText('mgst_… from gadgets.muse.ai')
        form.addRow('SDK token', token)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() and ports.currentData():
            self.worker.begin_pair(ports.currentData(), token.text().strip())
        token.clear()

    def showEvent(self, event):
        super().showEvent(event)
        _set_win11_dark_titlebar(self, self.bridge.ui_theme != 'light')
        if hasattr(self, 'companion'):
            self.companion.present()

    def closeEvent(self, event):
        if self._closed:
            event.accept()
            return
        self.bridge._poll_timer.stop()
        self.bridge._emit_timer.stop()
        if hasattr(self, 'companion'):
            self.companion.shutdown()
        if hasattr(self, 'voice_controls'):
            self.voice_controls.shutdown()
        if hasattr(self, 'owner_checks'):
            self.owner_checks.close()
        self.worker.catalog.preference('last_conversation', self.bridge.current_id)
        self.worker.catalog.preference('window_geometry', bytes(self.saveGeometry()).hex())
        self.worker.close()
        self._closed = True
        event.accept()
