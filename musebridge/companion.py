"""Floating Atlas companion with live desktop awareness, voice reactivity, and agency."""
from pathlib import Path
import math
import os
import sys
import time

from PySide6.QtCore import Qt, QPoint, QRectF, QRect, QTimer, QUrl, QEvent
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QRegion, QTransform
from PySide6.QtWidgets import (
    QApplication, QWidget, QHBoxLayout, QAbstractButton, QPushButton,
    QLabel, QMenu, QFileDialog, QFrame,
)

from .companion_engine import (
    CompanionEngine,
    DesktopProbe,
    DesktopSnapshot,
    RectBox,
    companion_agency_enabled,
    get_companion_settings,
    set_companion_settings,
)
from .companion_overlay import SpotlightOverlay, ThoughtBubble
from .look_here import GlobalHotkeyFilter, WiggleDetector, capture_focus_region
from .main_chat import MainChatPanel, connection_label
from .presentation import icon


ASSETS = Path(__file__).parent / 'assets' / 'atlas'
IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.gif', '.webp'}


def clamped_position(position, size, available):
    """Keep the entire widget within available display bounds, including negatives."""
    return QPoint(
        max(available.left(), min(position.x(), available.right() - size.width() + 1)),
        max(available.top(), min(position.y(), available.bottom() - size.height() + 1)),
    )


class AvatarFace(QAbstractButton):
    def __init__(self, companion):
        super().__init__(companion)
        self.companion = companion
        self.frame = QImage()
        self.origin = None
        self.start = None
        self.dragged = False
        self.drop_active = False
        self.setAcceptDrops(True)
        self.setAccessibleName('Atlas · open Main conversation; drag to move')
        self.setToolTip('Click to chat with Atlas · drag to move · drop files to attach · right-click for options')
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect = QRectF(self.rect())

        # Voice-reactive halo behind Atlas during active calls
        if self.companion.voice_active:
            u_lvl = self.companion.voice_user_level
            a_lvl = self.companion.voice_atlas_level
            if a_lvl >= u_lvl and a_lvl > 0.03:
                glow = QColor('#818cf8')
                strength = min(1.0, 0.25 + a_lvl * 0.75)
                spread = 2.0 + a_lvl * 5.0
            else:
                glow = QColor('#34d399') if u_lvl > 0.03 else QColor('#38bdf8')
                strength = min(1.0, 0.22 + u_lvl * 0.78)
                spread = 1.5 + u_lvl * 4.5
            halo_outer = QColor(glow)
            halo_outer.setAlpha(int(95 * strength))
            painter.setPen(QPen(halo_outer, 6.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(rect.adjusted(6 - spread * 0.4, 6 - spread * 0.4, -6 + spread * 0.4, -6 + spread * 0.4))
            halo_inner = QColor(glow)
            halo_inner.setAlpha(int(210 * strength))
            painter.setPen(QPen(halo_inner, 2.0))
            painter.drawEllipse(rect.adjusted(8, 8, -8, -8))

        if self.drop_active:
            painter.setPen(QPen(QColor('#6366f1'), 2.5, Qt.PenStyle.DashLine))
            painter.setBrush(QColor(99, 102, 241, 28))
            painter.drawRoundedRect(rect.adjusted(3, 3, -3, -3), 18, 18)

        path = QPainterPath()
        path.addRoundedRect(rect, 16, 16)
        if not self.companion.cutout_mode:
            painter.setClipPath(path)
            painter.fillRect(self.rect(), QColor('#171c29' if self.companion.dark else '#ffffff'))

        if not self.frame.isNull():
            bob = 0.0
            if self.companion.cutout_mode and not self.companion.reduced_motion:
                bob = math.sin(self.companion.motion_phase) * 1.3
                if self.companion.voice_active:
                    bob -= self.companion.voice_atlas_level * 4.2
                bob += self.companion.engine.bounce_offset
            target_rect = rect.adjusted(2, 2 + bob, -2, -2 + bob)
            img = self.frame
            if self.companion.cutout_mode and self.companion.engine.facing_left:
                img = img.transformed(QTransform().scale(-1, 1))
            painter.drawImage(target_rect, img)
        else:
            painter.setPen(QColor('#8fa8ee'))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, 'Atlas\nOpen Main')

        # Mood badge (curious / happy / sleeping)
        badge = self.companion._mood_badge_text()
        if badge:
            painter.setClipping(False)
            pill = QRectF(rect.right() - 28, rect.top() + 4, 24, 18)
            painter.setBrush(QColor(15, 23, 42, 226))
            painter.setPen(QPen(QColor('#64748b'), 1.0))
            painter.drawRoundedRect(pill, 9, 9)
            if badge == 'curious':
                # Crisp vector magnifying glass icon
                cx, cy = pill.center().x() - 1.5, pill.center().y() - 0.8
                painter.setPen(QPen(QColor('#38bdf8'), 1.6))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QRectF(cx - 4.0, cy - 4.0, 7.6, 7.6))
                painter.drawLine(QPoint(int(cx + 2.5), int(cy + 2.5)), QPoint(int(cx + 5.5), int(cy + 5.5)))
            else:
                painter.setPen(QColor('#f472b6' if badge == '♥' else '#cbd5e1'))
                painter.setFont(QFont('Segoe UI', 9, QFont.Weight.Bold))
                painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, badge)

        if self.hasFocus():
            painter.setClipping(False)
            painter.setPen(QColor('#5179e8'))
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 16, 16)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.origin = event.globalPosition().toPoint()
            self.start = self.companion.pos()
            self.dragged = False
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.origin is not None:
            delta = event.globalPosition().toPoint() - self.origin
            if delta.manhattanLength() >= QApplication.startDragDistance():
                self.dragged = True
            if self.dragged:
                self.companion.move_bounded(self.start + delta)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.origin is not None:
            dragged = self.dragged
            self.origin = None
            if dragged:
                self.companion.save_position()
                playfulness = self.companion.companion_settings.get('playfulness', 'cozy')
                self.companion.engine.notify_user_drag(
                    self.companion.x(),
                    self.companion.y(),
                    playfulness=playfulness,
                )
            else:
                self.clicked.emit()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.origin = None
            self.companion.pat_head()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def dragEnterEvent(self, event):
        mime = event.mimeData()
        if mime.hasUrls() or mime.hasText() or mime.hasImage():
            self.drop_active = True
            self.update()
            event.acceptProposedAction()
            return
        event.ignore()

    def dragLeaveEvent(self, event):
        self.drop_active = False
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self.drop_active = False
        self.update()
        if self.companion.handle_drop(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()


class AtlasCompanion(QWidget):
    def __init__(self, owner):
        super().__init__(
            None,
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.owner, self.worker = owner, owner.worker
        self.catalog = self.worker.catalog
        self.setWindowTitle('Atlas companion')
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.dark = bool(self.catalog.preference('atlas_dark', default=False))
        self.reduced_motion = bool(self.catalog.preference('atlas_reduced_motion', default=False))
        self.custom = self.catalog.preference('atlas_custom', default='')
        self.portrait_animations = bool(self.catalog.preference('atlas_portrait_animations', default=False))
        self.companion_settings = get_companion_settings(self.catalog)
        self.cutout_mode = False
        self.motion_phase = 0.0
        self.quick_open = False
        self.hovered = False
        self.menu_open = False
        self.state = 'idle'
        self.player = self.sink = None
        self.video_frames = 0
        self.failed_video = set()
        self.positioned = False
        self.closed = False
        self.connected = None

        # Phase 2 state & helpers
        self.engine = CompanionEngine(int(self.catalog.preference('atlas_size', default=144)))
        self.probe = DesktopProbe()
        self.wiggle = WiggleDetector()
        self.bubble = ThoughtBubble()
        self.spotlight = SpotlightOverlay()
        self.hotkey_filter = GlobalHotkeyFilter(lambda: QTimer.singleShot(0, lambda: self.trigger_look_here(source='hotkey')))
        self.voice_active = False
        self.voice_user_level = 0.0
        self.voice_atlas_level = 0.0
        self._ambient_mood = None
        self._badge_until = 0.0
        self._ducked_hidden = False
        self._last_pip_sig = None
        self._last_screen_count = len(QApplication.instance().screens())

        self.panel = MainChatPanel(owner)
        self.panel.stateChanged.connect(self.set_state)
        self.worker.status.connect(self.connection_state)
        self.worker.activity.connect(self.work_control_state)
        if hasattr(self.worker, 'voice_levels'):
            self.worker.voice_levels.connect(self.on_voice_levels)
        if hasattr(self.worker, 'companion_command'):
            self.worker.companion_command.connect(self.handle_agent_command)

        self.face = AvatarFace(self)
        self.face.clicked.connect(self.open_quick_chat)

        self.controls = QFrame(self)
        self.controls.setObjectName('petControls')
        controls = QHBoxLayout(self.controls)
        controls.setContentsMargins(4, 2, 4, 2)
        controls.setSpacing(0)
        for label, symbol, callback in (
            ('Quick chat with Atlas · Main', 'chat', self.open_quick_chat),
            ('Look here (share cursor region)', 'search', lambda: self.trigger_look_here(source='button')),
            ('Voice conversation', 'mic', self.open_voice),
            ('Review side-chat activity', 'activity', self.work_menu),
            ('Atlas options', 'more', self.options_menu),
        ):
            button = QPushButton()
            button.setIcon(icon(symbol, '#52627f'))
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.setFixedSize(32, 32)
            button.clicked.connect(callback)
            controls.addWidget(button)
        self.controls.setFixedSize(168, 36)
        self.controls.hide()

        # Compact inline call controls shown during active voice calls
        self.voice_bar = QFrame(self)
        self.voice_bar.setObjectName('petVoiceBar')
        vlayout = QHBoxLayout(self.voice_bar)
        vlayout.setContentsMargins(4, 2, 4, 2)
        vlayout.setSpacing(2)
        self._voice_mute_btn = QPushButton('Mute')
        self._voice_mute_btn.setFixedHeight(26)
        self._voice_mute_btn.clicked.connect(self._toggle_voice_mute)
        self._voice_look_btn = QPushButton('Look')
        self._voice_look_btn.setFixedHeight(26)
        self._voice_look_btn.setToolTip('Share region under cursor (Ctrl+Alt+L)')
        self._voice_look_btn.clicked.connect(lambda: self.trigger_look_here(source='voice'))
        self._voice_interrupt_btn = QPushButton('Stop')
        self._voice_interrupt_btn.setFixedHeight(26)
        self._voice_interrupt_btn.setToolTip('Interrupt Atlas speaking')
        self._voice_interrupt_btn.clicked.connect(self.worker.interrupt_voice)
        self._voice_end_btn = QPushButton('End')
        self._voice_end_btn.setFixedHeight(26)
        self._voice_end_btn.setToolTip('Hang up voice call')
        self._voice_end_btn.clicked.connect(self.worker.end_voice)
        for btn in (self._voice_mute_btn, self._voice_look_btn, self._voice_interrupt_btn, self._voice_end_btn):
            vlayout.addWidget(btn)
        self.voice_bar.setFixedSize(196, 32)
        self.voice_bar.hide()

        # Orbiting side-chat status pips (up to 4)
        self.chat_pips: list[QPushButton] = []
        for _ in range(4):
            pip = QPushButton('', self)
            pip.setFixedSize(14, 14)
            pip.setCursor(Qt.CursorShape.PointingHandCursor)
            pip._target_cid = None
            pip.clicked.connect(lambda checked=False, btn=pip: self._open_side_chat(btn._target_cid) if btn._target_cid else None)
            pip.hide()
            self.chat_pips.append(pip)

        self.handle = QPushButton(self)
        self.handle.setObjectName('petHandle')
        self.handle.setAccessibleName('Open Atlas quick chat')
        self.handle.setFixedSize(24, 6)
        self.handle.clicked.connect(self.open_quick_chat)
        self.notice = QLabel('Main · Offline', self)
        self.notice.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.notice.setWordWrap(True)
        self.notice.setFixedHeight(28)
        self.notice.hide()
        from .companion_quick_chat import QuickChat
        self.quick = QuickChat(self)
        self.quick.hide()

        self.hover_timer = QTimer(self)
        self.hover_timer.setSingleShot(True)
        self.hover_timer.setInterval(240)
        self.hover_timer.timeout.connect(self.collapse_hover)

        self.motion_timer = QTimer(self)
        self.motion_timer.setInterval(120)
        self.motion_timer.timeout.connect(self.motion_tick)

        self.physics_timer = QTimer(self)
        self.physics_timer.setInterval(33)
        self.physics_timer.timeout.connect(self._physics_tick)

        self.awareness_timer = QTimer(self)
        self.awareness_timer.setInterval(250)
        self.awareness_timer.timeout.connect(self.engine_tick)

        self.pip_timer = QTimer(self)
        self.pip_timer.setInterval(3000)
        self.pip_timer.timeout.connect(self.refresh_chat_pips)

        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self.options_menu)
        self.state_timer = QTimer(self)
        self.state_timer.setSingleShot(True)
        self.state_timer.timeout.connect(self._on_state_timeout)

        self.apply_appearance()
        self.set_avatar_size(self.catalog.preference('atlas_size', default=144), persist=False)
        self.set_ghost_mode(bool(self.companion_settings.get('ghost_click_through', False)), persist=False)
        application = QApplication.instance()
        application.screenAdded.connect(self.displays_changed)
        application.screenRemoved.connect(self.displays_changed)
        for screen in application.screens():
            self.watch_screen(screen)
        application.screenAdded.connect(self.watch_screen)

    def _is_offscreen(self) -> bool:
        return QApplication.platformName() in ('offscreen', 'minimal')

    def _mood_badge_text(self) -> str:
        if time.monotonic() < self._badge_until and self.state == 'happy':
            return '♥'
        if self.state == 'curious':
            return 'curious'
        if self.state == 'sleeping' or self._ambient_mood == 'sleeping':
            return 'zZ'
        return ''

    def _on_state_timeout(self):
        self._badge_until = 0.0
        self.set_state(self.notice.toolTip(), 'idle')

    def reload_settings(self):
        self.companion_settings = get_companion_settings(self.catalog)
        self.set_ghost_mode(bool(self.companion_settings.get('ghost_click_through', False)), persist=False)
        self._sync_hotkey()
        if self.companion_settings.get('mode') == 'parked':
            self.spotlight.clear()
        clamped = self.engine.clamp_size(self.avatar_size, self.companion_settings)
        if clamped != self.avatar_size:
            self.set_avatar_size(clamped, persist=True)

    def _sync_hotkey(self):
        if self._is_offscreen() or self.closed:
            return
        want = bool(self.companion_settings.get('look_here_hotkey', True)) and not self.catalog.preference('atlas_hidden', default=False)
        if want and not self.hotkey_filter.registered:
            self.hotkey_filter.register()
        elif not want and self.hotkey_filter.registered:
            self.hotkey_filter.unregister()

    def watch_screen(self, screen):
        screen.availableGeometryChanged.connect(self.displays_changed)

    def paintEvent(self, event):
        pass  # Only the avatar and visible control islands paint; no surrounding card.

    def apply_appearance(self):
        foreground = '#e0e7f8' if self.dark else '#34415c'
        hover = '#2c3750' if self.dark else '#eef2fa'
        self.setStyleSheet(
            'QPushButton {border:0;border-radius:5px;padding:5px;color:' + foreground + ';}'
            'QPushButton:hover {background:' + hover + ';}'
            'QLabel {color:' + foreground + ';font-size:10px;background:transparent;}'
            'QFrame#petControls {background:white;border-radius:18px;}'
            'QFrame#petVoiceBar {background:#0f172a;border:1px solid #334155;border-radius:16px;}'
            'QFrame#petVoiceBar QPushButton {color:#f1f5f9;font-size:11px;font-weight:600;padding:2px 6px;border-radius:10px;}'
            'QFrame#petVoiceBar QPushButton:hover {background:#1e293b;}'
            'QPushButton#petHandle {background:white;border-radius:3px;padding:0;}'
        )
        self.load_still()
        self.update()
        self.update_video()

    def _asset_root(self):
        if bool(self.catalog.preference('atlas_use_synced', default=True)):
            from .avatar_sync import synced_asset_root
            synced = synced_asset_root(self.worker.store.directory)
            if synced is not None:
                return synced
        return ASSETS

    def load_still(self):
        path = Path(self.custom) if self.custom else None
        if path and (path.parent != self.worker.store.directory or path.name != 'atlas-custom.webp'):
            path = None
        if not path:
            root = self._asset_root()
            state_name = 'waking' if self.state == 'curious' else ('milestone' if self.state == 'happy' else ('idle' if self.state == 'sleeping' else self.state))
            state = root / 'stills' / ('atlas-state-' + state_name + '-darkmode.webp')
            preferred_still = root / 'stills' / ('atlas-still-darkmode.webp' if self.dark else 'atlas-still.webp')
            if not preferred_still.is_file():
                preferred_still = ASSETS / 'stills' / ('atlas-still-darkmode.webp' if self.dark else 'atlas-still.webp')
            path = state if self.dark and state.is_file() else preferred_still
            if not self.portrait_animations and (root / 'atlas-cutout.png').is_file():
                path = root / 'atlas-cutout.png'
            elif root != ASSETS and (root / 'stills' / ('atlas-still-darkmode.webp' if self.dark else 'atlas-still.webp')).is_file():
                path = root / 'stills' / ('atlas-still-darkmode.webp' if self.dark else 'atlas-still.webp')
            elif not self.portrait_animations and (ASSETS / 'atlas-cutout.png').is_file():
                path = ASSETS / 'atlas-cutout.png'
        image = QImage(str(path))
        if image.isNull() and self.custom:
            image = QImage(str(ASSETS / 'stills' / 'atlas-still.webp'))
        self.face.frame = (
            image.scaled(512, 512, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            if not image.isNull()
            else image
        )
        self.cutout_mode = image.hasAlphaChannel() and not self.portrait_animations
        self.face.update()

    def set_state(self, text, animation='idle'):
        if self.closed:
            return
        self.state_timer.stop()
        self.state = animation
        self.notice.setText(text if len(text) < 48 else 'Main · inspect message')
        self.notice.setToolTip(text)
        self.face.setToolTip('Atlas · Main\n' + text + '\nClick for quick chat · drag to move · drop files to attach')
        self.handle.setToolTip(text)
        self.load_still()
        playing = self.update_video()
        if animation in ('milestone', 'waking', 'curious', 'happy'):
            self.state_timer.start(20000 if playing else 5000)

    def connection_state(self, text):
        label = connection_label(text)
        if label is None:
            return
        if label == 'Connecting…':
            self.connected = False
            self.set_state('Connecting…', 'waking')
        elif label == 'Connected':
            if self.connected is not True:
                self.set_state('Main · Connected')
            self.connected = True
        else:
            self.connected = False
            self.set_state('Main · ' + label)

    def work_control_state(self, text):
        if text.startswith('Work paused'):
            self.panel.set_state('Work paused · use Atlas options to resume')
            self.bubble.dismiss()
            self.spotlight.clear()
        elif text == 'Local work enabled':
            self.panel.set_state('Local work enabled')

    def update_video(self):
        if self.closed:
            return False
        root = self._asset_root()
        folder = 'animations-darkmode' if self.dark else 'animations'
        state_name = 'waking' if self.state == 'curious' else ('milestone' if self.state == 'happy' else ('idle' if self.state == 'sleeping' else self.state))
        filename = 'atlas-' + state_name + ('-darkmode' if self.dark else '') + '.mp4'
        path = root / folder / filename
        if not path.is_file():
            path = ASSETS / folder / filename
        can_play = (
            self.isVisible()
            and self.portrait_animations
            and not self.reduced_motion
            and not self.custom
            and path.is_file()
            and str(path) not in self.failed_video
            and not self._is_offscreen()
        )
        if not can_play:
            if self.player:
                self.player.stop()
            return False
        if self.player is None:
            try:
                from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
                self.player = QMediaPlayer(self)
                self.sink = QVideoSink(self)
                self.player.setVideoSink(self.sink)
                # No audio output is created, even if replacement media has audio.
                self.sink.videoFrameChanged.connect(self.video_frame)
                self.player.errorOccurred.connect(self.video_error)
                self.player.mediaStatusChanged.connect(self.media_status)
            except (ImportError, RuntimeError):
                self.failed_video.add(str(path))
                return False
        from PySide6.QtMultimedia import QMediaPlayer
        url = QUrl.fromLocalFile(str(path.resolve()))
        if self.player.source() != url:
            self.player.stop()
            self.player.setSource(url)
        self.player.setLoops(1 if state_name in ('milestone', 'waking') else QMediaPlayer.Loops.Infinite.value)
        self.player.play()
        return True

    def media_status(self, status):
        if status.name == 'EndOfMedia' and self.state in ('milestone', 'waking', 'curious', 'happy'):
            self.set_state(self.notice.toolTip(), 'idle')

    def video_frame(self, frame):
        if not self.isVisible() or self.reduced_motion or self.closed or not self.portrait_animations or self.custom:
            return
        image = frame.toImage()
        if not image.isNull():
            self.face.frame = image
            self.video_frames += 1
            self.face.update()

    def video_error(self, *unused):
        self.failed_video.add(self.player.source().toLocalFile())
        self.player.stop()
        self.load_still()

    def available(self, point=None):
        if '--secondary-screen' in sys.argv:
            return self.owner.screen().availableGeometry()
        screen = QApplication.screenAt(point if point is not None else self.pos()) or self.owner.screen()
        return screen.availableGeometry()

    def move_bounded(self, point):
        clamped = clamped_position(point, self.size(), self.available(point))
        self.move(clamped)
        self.engine.sync_position(clamped.x(), clamped.y())
        if self.panel.isVisible():
            self.place_panel()

    def save_position(self):
        self.catalog.preference('atlas_position', [self.x(), self.y()])

    def reset_position(self):
        area = self.owner.screen().availableGeometry()
        self.move_bounded(QPoint(area.right() - self.width() - 24, area.bottom() - self.height() - 24))
        self.positioned = True
        self.save_position()

    def displays_changed(self, *unused):
        if self.closed:
            return
        self.move_bounded(self.pos())
        current_count = len(QApplication.instance().screens())
        # Only re-save position if we are not simply preserving across transient offscreen changes
        if current_count >= self._last_screen_count:
            self.save_position()
        self._last_screen_count = current_count

    def present(self, explicit=False):
        if self.closed:
            return
        if self.catalog.preference('atlas_hidden', default=False) and not explicit:
            return
        if explicit:
            self.catalog.preference('atlas_hidden', False)
        if not self.positioned:
            position = self.catalog.preference('atlas_position')
            if isinstance(position, list) and len(position) == 2 and all(isinstance(v, int) for v in position):
                self.move_bounded(QPoint(*position))
                self.positioned = True
            else:
                self.reset_position()
        self.move_bounded(self.pos())
        self.show()
        if not self.reduced_motion:
            self.motion_timer.start()
        if not self._is_offscreen():
            self.awareness_timer.start()
            self.pip_timer.start()
            self._sync_hotkey()
        self.refresh_chat_pips()
        self.update_video()

    def reflow(self):
        if not hasattr(self, 'quick') or not hasattr(self, 'avatar_size'):
            return
        width, face = 340, self.avatar_size
        face_left = (width - face) // 2
        self.face.move(face_left, 0)
        self.handle.move((width - 24) // 2, face + 8)
        self.controls.move((width - self.controls.width()) // 2, face + 6)
        self.voice_bar.move((width - self.voice_bar.width()) // 2, face + 6)
        self.quick.setGeometry(0, face + 8, width, self.quick.wanted_height())

        show_voice = self.voice_active and not self.hovered and not self.quick_open
        self.quick.setVisible(self.quick_open)
        self.controls.setVisible(self.hovered and not self.quick_open)
        self.voice_bar.setVisible(show_voice)
        self.handle.setVisible(not self.hovered and not self.quick_open and not show_voice)

        extra = self.quick.wanted_height() + 8 if self.quick_open else 42 if (self.hovered or show_voice) else 18
        self.setFixedSize(width, face + extra)

        # Position orbiting side-chat status pips safely to the right of the face (below mood badge, never near (2, 2))
        pip_x = min(width - 18, face_left + face - 4)
        for i, pip in enumerate(self.chat_pips):
            pip.move(pip_x, 28 + i * 20)

        mask = QRegion(self.face.geometry())
        visible = self.quick if self.quick_open else self.controls if self.hovered else self.voice_bar if show_voice else self.handle
        mask |= QRegion(visible.geometry())
        mask |= QRegion(QRect(width // 2 - 8, face, 16, 12))
        for pip in self.chat_pips:
            if not pip.isHidden():
                mask |= QRegion(pip.geometry())
        self.setMask(mask)
        if self.positioned:
            self.move_bounded(self.pos())

    def enterEvent(self, event):
        self.hover_timer.stop()
        self.hovered = True
        self.reflow()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hover_timer.start()
        super().leaveEvent(event)

    def collapse_hover(self):
        if self.menu_open or QApplication.activePopupWidget():
            return
        self.hovered = False
        self.reflow()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.close_quick_chat()
            return True
        return super().eventFilter(watched, event)

    def motion_tick(self):
        if self.isVisible() and not self.isMinimized() and self.cutout_mode and not self.reduced_motion:
            self.motion_phase += 0.14 if self._ambient_mood != 'working' else 0.24
            self.face.update()

    def _physics_tick(self):
        if self.closed or not self.isVisible():
            return
        tx, ty, tsize, _bounce, moving = self.engine.step_physics(0.033)
        target_int = round(self.engine.target_size)
        if tsize != self.avatar_size and (abs(tsize - self.avatar_size) >= 4 or tsize == target_int):
            self.set_avatar_size(tsize, persist=False, sync_engine=False)
        if abs(tx - self.x()) >= 1 or abs(ty - self.y()) >= 1:
            self.move_bounded(QPoint(tx, ty))
        self.face.update()
        if not moving and self.engine.bounce_amp <= 0.15:
            self.physics_timer.stop()

    def _ensure_physics_running(self):
        if self._is_offscreen():
            # Step once immediately in tests so state reflects without relying on async timers
            tx, ty, tsize, _bounce, _moving = self.engine.step_physics(0.25)
            if tsize != self.avatar_size:
                self.set_avatar_size(tsize, persist=False)
            self.move_bounded(QPoint(tx, ty))
            self.face.update()
            return
        if not self.physics_timer.isActive():
            self.physics_timer.start()

    def engine_tick(self, snapshot: DesktopSnapshot | None = None):
        """Run one awareness evaluation (wiggle detection, fullscreen duck, cursor dodge, window perch)."""
        if self.closed:
            return
        if snapshot is None:
            snapshot = self.probe.snapshot(QApplication.instance().screens(), os.getpid())

        # Wiggle Look-Here detection (live mode or when explicitly enabled)
        mode = self.companion_settings.get('mode', 'copilot')
        if self.companion_settings.get('look_here_wiggle', True) and mode in ('live', 'copilot'):
            wiggle_pt = self.wiggle.add_sample(snapshot.cursor[0], snapshot.cursor[1], snapshot.now)
            if wiggle_pt is not None and not self.engine.ducked_fullscreen:
                if mode == 'live':
                    self.trigger_look_here(QPoint(wiggle_pt[0], wiggle_pt[1]), source='wiggle', snapshot=snapshot)
                    return

        any_working = bool(self.worker.pending_sends) or bool(
            self.catalog.rows("SELECT 1 FROM runs WHERE state IN ('sending','acknowledged') LIMIT 1")
        )

        busy = bool(self.hovered or self.quick_open or self.menu_open or self.face.origin is not None)
        decision = self.engine.evaluate(
            snapshot,
            self.companion_settings,
            widget_size=(self.width(), self.height()),
            busy_interacting=busy,
            any_chat_working=any_working,
        )

        if decision['duck']:
            self._ducked_hidden = True
            self.awareness_timer.setInterval(1000)
            if not self.isHidden():
                self.hide()
                self.bubble.dismiss()
                self.spotlight.clear()
            return
        elif self._ducked_hidden:
            self._ducked_hidden = False
            self.awareness_timer.setInterval(250)
            if not self.catalog.preference('atlas_hidden', default=False):
                self.show()
                if not self.reduced_motion:
                    self.motion_timer.start()
                if not self._is_offscreen():
                    self.pip_timer.start()
        elif self.isHidden() and not self.catalog.preference('atlas_hidden', default=False):
            self.show()

        self._ambient_mood = decision['ambient_mood']
        if decision['facing_left'] is not None:
            self.engine.facing_left = bool(decision['facing_left'])
        if decision['target'] is not None:
            self.engine.set_target(
                decision['target'][0],
                decision['target'][1],
                face_toward_x=snapshot.cursor[0],
            )
            self._ensure_physics_running()
        elif self._ambient_mood == 'sleeping' and self.state == 'idle':
            self.face.update()

    # --- Voice Reactivity (1B) ---

    def _toggle_voice_mute(self):
        muted = bool(self.worker.voice and self.worker.voice.audio and self.worker.voice.audio.muted)
        self.worker.mute_voice(not muted)
        self._voice_mute_btn.setText('Unmute' if not muted else 'Mute')

    def on_voice_levels(self, user_level: float, atlas_level: float, active: bool):
        if self.closed:
            return
        was_active = self.voice_active
        self.voice_active = bool(active)
        self.voice_user_level = max(0.0, min(1.0, float(user_level)))
        self.voice_atlas_level = max(0.0, min(1.0, float(atlas_level)))

        if self.voice_active and not was_active:
            muted = bool(self.worker.voice and self.worker.voice.audio and self.worker.voice.audio.muted)
            self._voice_mute_btn.setText('Unmute' if muted else 'Mute')
            if (
                self.companion_settings.get('auto_live_on_voice', True)
                and self.companion_settings.get('mode') != 'live'
            ):
                self.engine.voice_saved_mode = self.companion_settings['mode']
                self.companion_settings['mode'] = 'live'
                set_companion_settings(self.catalog, {'mode': 'live'})
            self.reflow()
        elif not self.voice_active and was_active:
            if self.engine.voice_saved_mode is not None:
                prev = self.engine.voice_saved_mode
                self.engine.voice_saved_mode = None
                self.companion_settings['mode'] = prev
                set_companion_settings(self.catalog, {'mode': prev})
            self.reflow()

        self.face.update()

    # --- Look Here (1A) ---

    def trigger_look_here(
        self,
        point: QPoint | None = None,
        *,
        source: str = 'hotkey',
        snapshot: DesktopSnapshot | None = None,
        source_image=None,
    ) -> dict | None:
        """Capture around the cursor, move Atlas to peek beside it, spotlight it, and send/attach to Atlas."""
        if self.closed:
            return None
        snap = snapshot or self.probe.snapshot(QApplication.instance().screens(), os.getpid())
        if self.companion_settings.get('duck_fullscreen', True) and snap.foreground and snap.foreground.is_fullscreen and not snap.foreground.is_own_process:
            return None

        cx, cy = (point.x(), point.y()) if point is not None else snap.cursor
        win_title = snap.foreground.title if snap.foreground else ''
        attachment, meta = capture_focus_region(
            cx,
            cy,
            window_title=win_title,
            source_image=source_image,
        )

        # Glide Atlas near the focus region and face toward it
        avail = self.available(QPoint(cx, cy))
        gx = cx + 70 if (cx + 70 + self.width() <= avail.right()) else max(avail.left(), cx - self.width() - 50)
        gy = max(avail.top() + 8, min(cy - self.avatar_size // 2, avail.bottom() - self.height() - 8))
        self.engine.set_target(gx, gy, face_toward_x=cx)
        if self.companion_settings.get('playfulness', 'cozy') != 'focused':
            self.engine.trigger_bounce(5.0)
        self._ensure_physics_running()

        self.set_state('Looking here…', 'curious')
        self.spotlight.highlight(QRect(cx - 56, cy - 56, 112, 112), label='Look Here', duration_s=2.4)
        self.show_thought('Peeking here…', kind='bubble', duration_s=3.5)

        target_cid = 'main'
        if self.voice_active and self.worker.voice:
            target_cid = self.worker.voice.conversation_id
        elif getattr(self.owner, 'is_modern_ui', False):
            target_cid = self.owner.current_id

        if self.worker.core is not None:
            self.worker.send(meta['caption'], attachment, conversation_id=target_cid)
        else:
            self.worker.attachments.draft(target_cid, attachment)
            self.show_thought('Captured region! Connect to send to Atlas.', kind='bubble', duration_s=4.5)
        if getattr(self.owner, 'is_modern_ui', False) and hasattr(self.owner, 'bridge'):
            self.owner.bridge.schedule_emit()
        return meta

    # --- Head Pat & Thought Bubbles (4C / 3B) ---

    def _effective_dark(self) -> bool:
        if self.dark:
            return True
        if getattr(self.owner, 'is_modern_ui', False) and hasattr(self.owner, 'bridge'):
            return getattr(self.owner.bridge, 'ui_theme', 'dark') == 'dark'
        return False

    def show_thought(self, text: str, *, kind: str = 'bubble', duration_s: float = 5.0) -> None:
        if self.closed or self.isHidden():
            return
        anchor = QRect(self.mapToGlobal(self.face.pos()), self.face.size())
        self.bubble.show_near(
            anchor,
            self.available(),
            text,
            kind=kind,
            duration_s=duration_s,
            dark=self._effective_dark(),
        )

    def pat_head(self) -> None:
        if self.closed:
            return
        if self.companion_settings.get('playfulness', 'cozy') == 'focused':
            return
        self._badge_until = time.monotonic() + 3.0
        self.engine.trigger_bounce(8.0)
        self._ensure_physics_running()
        self.set_state('Atlas is happy!', 'happy')
        self.show_thought('Ready whenever you are!', kind='bubble', duration_s=2.5)

    # --- Orbiting Side-Chat Pips (4A) ---

    def refresh_chat_pips(self) -> None:
        if self.closed:
            return
        from .remote_sync import remote_sources
        remotes = remote_sources(self.catalog)
        working_ids = {
            r['conversation_id']
            for r in self.catalog.rows("SELECT DISTINCT conversation_id FROM runs WHERE state IN ('sending','acknowledged') AND conversation_id != 'main'")
        } | {c for c in self.worker.pending_sends if c != 'main'}
        queued_ids = {
            r['conversation_id']
            for r in self.catalog.rows("SELECT DISTINCT conversation_id FROM request_queue_v1 WHERE state='pending' AND conversation_id != 'main'")
        }
        candidate_ids = list(dict.fromkeys([*sorted(working_ids), *sorted(queued_ids), *(cid for cid in remotes if cid != 'main')]))
        interesting = []
        if candidate_ids:
            placeholders = ','.join('?' for _ in candidate_ids)
            title_map = {
                r['id']: r['title']
                for r in self.catalog.rows(
                    f'SELECT id, title FROM conversations WHERE archived=0 AND id IN ({placeholders})',
                    tuple(candidate_ids),
                )
            }
            for cid in candidate_ids:
                if cid not in title_map:
                    continue
                if cid in working_ids:
                    st, color = 'Muse working', '#f59e0b'
                elif cid in remotes:
                    st, color = 'Android side-chat', '#a78bfa'
                else:
                    st, color = 'Queued follow-up', '#38bdf8'
                interesting.append((cid, title_map[cid], st, color))
                if len(interesting) >= 4:
                    break

        sig = tuple(interesting)
        if sig == self._last_pip_sig:
            return
        self._last_pip_sig = sig

        for idx, pip in enumerate(self.chat_pips):
            if idx < len(interesting):
                cid, title, st, color = interesting[idx]
                pip.setStyleSheet(
                    f'QPushButton{{background:{color};border:2px solid #0f172a;border-radius:7px;padding:0;}}'
                    f'QPushButton:hover{{border:2px solid #ffffff;}}'
                )
                pip.setToolTip(f'{title} · {st} (click to open)')
                pip._target_cid = cid
                pip.show()
            else:
                pip._target_cid = None
                pip.hide()
        self.reflow()

    def _open_side_chat(self, cid: str) -> None:
        self.owner.open_conversation(cid)
        self.show_harness()

    # --- Drag-and-Drop onto Atlas (1D) ---

    def handle_drop(self, mime) -> bool:
        if mime is None:
            return False
        target_cid = self.owner.current_id if getattr(self.owner, 'is_modern_ui', False) else 'main'
        if mime.hasUrls():
            urls = [u for u in mime.urls() if u.isLocalFile() or u.scheme() in ('http', 'https')]
            if not urls:
                return False
            attached_names = []
            for url in urls[:4]:
                if url.isLocalFile():
                    local_path = url.toLocalFile()
                    suffix = Path(local_path).suffix.casefold()
                    try:
                        if suffix in IMAGE_EXTS:
                            from .media import load_image
                            img = load_image(local_path)
                            self.worker.attachments.draft(target_cid, img)
                            attached_names.append(img.filename)
                        else:
                            meta = self.worker.router.artifacts.import_file(target_cid, local_path)
                            self.worker.router.artifacts.attach(target_cid, meta['id'])
                            attached_names.append(meta['filename'])
                    except (ValueError, OSError) as exc:
                        self.show_thought(str(exc), kind='bubble', duration_s=4.0)
                else:
                    existing = self.catalog.draft(target_cid)
                    line = url.toString()
                    self.catalog.draft(target_cid, (existing + '\n' + line).strip() if existing else line)
                    attached_names.append(line[:40])
            if attached_names:
                self.show_thought(f"Attached {', '.join(attached_names[:2])}", kind='bubble', duration_s=3.5)
                if getattr(self.owner, 'is_modern_ui', False) and hasattr(self.owner, 'bridge'):
                    self.owner.bridge.schedule_emit()
                return True
            return False

        if mime.hasImage():
            qimg = QImage(mime.imageData())
            if not qimg.isNull():
                from PySide6.QtCore import QBuffer, QIODevice
                buf = QBuffer()
                buf.open(QIODevice.OpenModeFlag.WriteOnly)
                qimg.save(buf, 'PNG')
                from .media import from_bytes
                att = from_bytes(bytes(buf.data()), 'image/png', 'dropped.png')
                self.worker.attachments.draft(target_cid, att)
                self.show_thought('Attached image!', kind='bubble', duration_s=3.0)
                if getattr(self.owner, 'is_modern_ui', False) and hasattr(self.owner, 'bridge'):
                    self.owner.bridge.schedule_emit()
                return True

        if mime.hasText() and mime.text().strip():
            existing = self.catalog.draft(target_cid)
            snippet = mime.text().strip()
            updated = (existing + '\n' + snippet).strip() if existing else snippet
            self.catalog.draft(target_cid, updated[:60_000])
            self.show_thought('Added text snippet to composer.', kind='bubble', duration_s=3.0)
            if getattr(self.owner, 'is_modern_ui', False) and hasattr(self.owner, 'bridge'):
                self.owner.bridge.schedule_emit()
            return True

        return False

    # --- Agent-Controlled Agency Dispatcher (3A-3C) ---

    def handle_agent_command(self, action: str, payload: dict) -> None:
        if self.closed:
            return
        if action == 'stop':
            self.bubble.dismiss()
            self.spotlight.clear()
            return
        if not companion_agency_enabled(self.catalog):
            return
        if self.engine.ducked_fullscreen:
            return

        if action == 'move':
            area = self.available()
            if 'x' in payload and 'y' in payload:
                pt = QPoint(int(payload['x']), int(payload['y']))
            else:
                anchor = payload.get('anchor', 'bottom_right')
                pad = 24
                if anchor == 'top_left':
                    pt = QPoint(area.left() + pad, area.top() + pad)
                elif anchor == 'top_right':
                    pt = QPoint(area.right() - self.width() - pad, area.top() + pad)
                elif anchor == 'bottom_left':
                    pt = QPoint(area.left() + pad, area.bottom() - self.height() - pad)
                elif anchor == 'center_edge':
                    pt = QPoint(area.right() - self.width() - pad, area.center().y() - self.height() // 2)
                elif anchor == 'near_foreground':
                    snap = self.probe.snapshot(QApplication.instance().screens(), os.getpid())
                    if snap.foreground and not snap.foreground.is_own_process:
                        r = snap.foreground.rect
                        pt = QPoint(r.right - self.width() - 140, max(area.top(), r.top - int(self.height() * 0.72)))
                    else:
                        pt = QPoint(area.right() - self.width() - pad, area.bottom() - self.height() - pad)
                else:
                    pt = QPoint(area.right() - self.width() - pad, area.bottom() - self.height() - pad)
            clamped = clamped_position(pt, self.size(), self.available(pt))
            self.engine.set_target(clamped.x(), clamped.y())
            self._ensure_physics_running()

        elif action == 'resize':
            clamped = self.engine.set_target_size(int(payload['size']), self.companion_settings)
            if self._is_offscreen():
                self.set_avatar_size(clamped, persist=False)
            else:
                self._ensure_physics_running()

        elif action == 'emote':
            mood = payload.get('mood', 'idle')
            duration_s = float(payload.get('duration_s', 6.0))
            if mood == 'happy':
                self._badge_until = time.monotonic() + duration_s
            self.set_state(f'Atlas · {mood}', mood)
            if mood != 'idle':
                self.state_timer.start(int(duration_s * 1000))

        elif action == 'say':
            self.show_thought(
                payload.get('text', ''),
                kind=payload.get('kind', 'bubble'),
                duration_s=float(payload.get('duration_s', 5.0)),
            )

        elif action == 'point':
            x = int(payload['x'])
            y = int(payload['y'])
            w = int(payload.get('width', 180))
            h = int(payload.get('height', 120))
            label = payload.get('label', '')
            dur = float(payload.get('duration_s', 2.8))
            target_rect = QRect(x, y, w, h)
            self.spotlight.highlight(target_rect, label=label, duration_s=dur)
            avail = self.available(QPoint(x, y))
            gx = x + w + 18 if (x + w + 18 + self.width() <= avail.right()) else max(avail.left(), x - self.width() - 18)
            gy = max(avail.top() + 8, min(y, avail.bottom() - self.height() - 8))
            self.engine.set_target(gx, gy, face_toward_x=x + w // 2)
            self.set_state(label or 'Look here', 'curious')
            self._ensure_physics_running()

        elif action == 'perch':
            target = payload.get('target', 'foreground_window')
            snap = self.probe.snapshot(QApplication.instance().screens(), os.getpid())
            area = self.available()
            if target == 'taskbar':
                pt = QPoint(area.right() - self.width() - 28, area.bottom() - self.height())
            elif target == 'corner':
                pt = QPoint(area.right() - self.width() - 24, area.bottom() - self.height() - 24)
            elif snap.foreground and not snap.foreground.is_own_process and not snap.foreground.is_fullscreen:
                r = snap.foreground.rect
                pt = QPoint(r.right - self.width() - 150, max(area.top(), r.top - int(self.height() * 0.72)))
            else:
                pt = QPoint(area.right() - self.width() - 24, area.bottom() - self.height() - 24)
            clamped = clamped_position(pt, self.size(), area)
            self.engine.set_target(clamped.x(), clamped.y())
            self._ensure_physics_running()

    def set_ghost_mode(self, enabled: bool, *, persist: bool = True):
        flag_on = bool(enabled)
        if persist:
            self.companion_settings = set_companion_settings(self.catalog, {'ghost_click_through': flag_on})
        self.setWindowOpacity(0.45 if flag_on else 1.0)
        was_visible = not self.isHidden()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, flag_on)
        self.setWindowFlag(Qt.WindowType.WindowTransparentForInput, flag_on)
        if was_visible:
            self.show()

    def _set_mode_from_menu(self, mode: str):
        self.companion_settings = set_companion_settings(self.catalog, {'mode': mode})
        self.reload_settings()
        if getattr(self.owner, 'is_modern_ui', False) and hasattr(self.owner, 'bridge'):
            self.owner.bridge.schedule_emit()

    def _set_playfulness_from_menu(self, level: str):
        self.companion_settings = set_companion_settings(self.catalog, {'playfulness': level})
        if getattr(self.owner, 'is_modern_ui', False) and hasattr(self.owner, 'bridge'):
            self.owner.bridge.schedule_emit()

    def _toggle_setting_from_menu(self, key: str, value: bool):
        self.companion_settings = set_companion_settings(self.catalog, {key: bool(value)})
        self.reload_settings()
        if getattr(self.owner, 'is_modern_ui', False) and hasattr(self.owner, 'bridge'):
            self.owner.bridge.schedule_emit()

    def open_quick_chat(self):
        self.present(explicit=True)
        self.quick_open = True
        self.reflow()
        self.raise_()
        self.activateWindow()
        self.quick.input.setFocus()

    def close_quick_chat(self):
        self.quick_open = False
        self.reflow()

    def open_voice(self):
        if getattr(self.owner, 'is_modern_ui', False):
            self.show_harness()
            if hasattr(self.owner, 'bridge'):
                self.owner.bridge.startVoice('')
            return
        from .voice_ui import show_voice
        show_voice(self.owner, self)

    def place_panel(self):
        area = self.available()
        chrome = self.panel.frameGeometry().size() - self.panel.size()
        self.panel.resize(
            min(self.panel.width(), area.width() - chrome.width()),
            min(self.panel.height(), area.height() - chrome.height()),
        )
        frame_size = self.panel.frameGeometry().size()
        x = self.x() - frame_size.width() - 12
        if x < area.left():
            x = self.x() + self.width() + 12
        point = QPoint(x, self.y() + self.height() - frame_size.height())
        self.panel.move(clamped_position(point, frame_size, area))

    def open_chat(self):
        if getattr(self.owner, 'is_modern_ui', False):
            self.close_quick_chat()
            self.owner.open_conversation('main')
            self.show_harness()
            return
        self.present(explicit=True)
        self.close_quick_chat()
        self.panel.load_header()
        self.panel.show()
        self.place_panel()
        self.panel.raise_()
        self.panel.activateWindow()
        self.panel.input.setFocus()

    def set_avatar_size(self, value, *, persist: bool = True, sync_engine: bool = True):
        try:
            px = int(value)
        except (TypeError, ValueError):
            px = 144
        px = self.engine.clamp_size(px, self.companion_settings)
        if px == getattr(self, 'avatar_size', None):
            return
        self.face.setFixedSize(px, px)
        self.avatar_size = px
        if sync_engine:
            self.engine.current_size = float(px)
            self.engine.target_size = float(px)
        self.reflow()
        if persist:
            self.catalog.preference('atlas_size', px)
        if self.positioned:
            self.move_bounded(self.pos())

    def import_avatar(self, filename):
        from .media import load_image
        image = load_image(filename)
        decoded = QImage.fromData(image.data)
        if decoded.isNull():
            raise ValueError('Avatar image could not be decoded')
        target = self.worker.store.directory / 'atlas-custom.webp'
        temporary = target.with_suffix('.new.webp')
        if not decoded.save(str(temporary), 'WEBP'):
            raise ValueError('Avatar image could not be saved')
        temporary.replace(target)
        self.custom = str(target)
        self.catalog.preference('atlas_custom', self.custom)
        self.apply_appearance()

    def choose_avatar(self):
        filename, _ = QFileDialog.getOpenFileName(self, 'Choose Atlas avatar', '', 'Images (*.png *.webp *.jpg *.jpeg)')
        if filename:
            try:
                self.import_avatar(filename)
            except (ValueError, OSError) as exc:
                self.panel.handle_activity(str(exc))
                self.open_chat()

    def use_bundled(self):
        self.custom = ''
        self.catalog.preference('atlas_custom', '')
        self.catalog.preference('atlas_use_synced', False)
        self.apply_appearance()

    def set_use_synced(self, enabled):
        self.catalog.preference('atlas_use_synced', bool(enabled))
        if enabled:
            self.custom = ''
            self.catalog.preference('atlas_custom', '')
        self.apply_appearance()

    def sync_avatar_now(self):
        if not self.worker.sync_avatar():
            self.panel.handle_activity('Connect to Muse before syncing Atlas avatar.')
            self.open_chat()

    def ask_publish_avatar(self):
        from .avatar_sync import avatar_publish_prompt
        self.panel.input.setPlainText(avatar_publish_prompt())
        self.open_chat()

    def set_dark(self, enabled):
        self.dark = bool(enabled)
        self.catalog.preference('atlas_dark', self.dark)
        self.apply_appearance()

    def set_reduced_motion(self, enabled):
        self.reduced_motion = bool(enabled)
        self.catalog.preference('atlas_reduced_motion', self.reduced_motion)
        self.load_still()
        self.update_video()
        if self.reduced_motion:
            self.motion_timer.stop()
        elif self.isVisible():
            self.motion_timer.start()

    def set_portrait_animations(self, enabled):
        self.portrait_animations = bool(enabled)
        self.catalog.preference('atlas_portrait_animations', self.portrait_animations)
        self.apply_appearance()

    def hide_companion(self):
        if not self.panel.close():
            return
        self._ducked_hidden = False
        self.close_quick_chat()
        self.bubble.dismiss()
        self.spotlight.clear()
        self.catalog.preference('atlas_hidden', True)
        self.save_position()
        self.hide()
        self.hotkey_filter.unregister()

    def show_harness(self):
        self.owner.showNormal()
        self.owner.raise_()
        self.owner.activateWindow()

    def options_menu(self, *unused):
        menu = QMenu(self)
        menu.addAction('Chat with Atlas · Main', self.open_chat)
        menu.addAction('Quick Main composer', self.open_quick_chat)
        menu.addAction('Look Here now (Ctrl+Alt+L)', lambda: self.trigger_look_here(source='menu'))
        menu.addAction('Voice conversation…', self.open_voice)
        from .acceptance_ui import show_owner_checks
        menu.addAction('Owner checks · Notepad and voice…', lambda: show_owner_checks(self.owner))
        menu.addAction('Open harness', self.show_harness)
        menu.addSeparator()

        mode_menu = menu.addMenu('Companion Mode')
        cur_mode = self.companion_settings.get('mode', 'copilot')
        for label, key in (('Parked (Quiet)', 'parked'), ('Co-Pilot', 'copilot'), ('Active Live', 'live')):
            act = mode_menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(cur_mode == key)
            act.triggered.connect(lambda checked=False, m=key: self._set_mode_from_menu(m))

        play_menu = menu.addMenu('Playfulness')
        cur_play = self.companion_settings.get('playfulness', 'cozy')
        for label, key in (('Focused', 'focused'), ('Cozy', 'cozy'), ('Playful', 'playful')):
            act = play_menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(cur_play == key)
            act.triggered.connect(lambda checked=False, p=key: self._set_playfulness_from_menu(p))

        for label, key in (
            ('Dodge cursor automatically', 'dodge_cursor'),
            ('Perch on windows & taskbar', 'perch_windows'),
            ('Follow active monitor', 'follow_monitor'),
            ('Duck for fullscreen games/video', 'duck_fullscreen'),
            ('Allow Atlas self-control (companion.*)', 'agency_enabled'),
            ('Ghost click-through fade', 'ghost_click_through'),
        ):
            act = menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(bool(self.companion_settings.get(key, True)))
            act.toggled.connect(lambda checked, k=key: self._toggle_setting_from_menu(k, checked))

        menu.addSeparator()
        dark = menu.addAction('Dark avatar')
        dark.setCheckable(True)
        dark.setChecked(self.dark)
        dark.toggled.connect(self.set_dark)
        motion = menu.addAction('Reduce motion')
        motion.setCheckable(True)
        motion.setChecked(self.reduced_motion)
        motion.toggled.connect(self.set_reduced_motion)
        portrait = menu.addAction('Portrait video animations')
        portrait.setCheckable(True)
        portrait.setChecked(self.portrait_animations)
        portrait.toggled.connect(self.set_portrait_animations)
        sizes = menu.addMenu('Avatar size')
        for label, size in [('Small', 112), ('Medium', 144), ('Large', 176)]:
            action = sizes.addAction(label)
            action.triggered.connect(lambda checked=False, value=size: self.set_avatar_size(value))
        menu.addAction('Choose avatar image…', self.choose_avatar)
        menu.addAction('Sync Atlas avatar from VM', self.sync_avatar_now)
        menu.addAction('Ask Atlas to publish updated avatar', self.ask_publish_avatar)
        from .avatar_sync import synced_asset_root
        if synced_asset_root(self.worker.store.directory) is not None:
            use_synced = menu.addAction('Use synced VM avatar')
            use_synced.setCheckable(True)
            use_synced.setChecked(bool(self.catalog.preference('atlas_use_synced', default=True)))
            use_synced.toggled.connect(self.set_use_synced)
        menu.addAction('Use supplied Atlas artwork', self.use_bundled)
        menu.addAction('Reset position', self.reset_position)
        menu.addSeparator()
        remote = menu.addMenu('Remote Mode (mobile/web)')
        from .remote_mode import get_remote_mode
        rc = get_remote_mode(self.catalog)
        off = remote.addAction('Off (local requests only)')
        off.setCheckable(True)
        off.setChecked(not rc['enabled'])
        off.triggered.connect(lambda: self.owner.apply_remote_mode(False))
        for label, prof in (('Remote · Read only', 'read_only'), ('Remote · Project work', 'project'), ('Remote · Desktop control', 'desktop')):
            act = remote.addAction(label)
            act.setCheckable(True)
            act.setChecked(rc['enabled'] and rc['profile'] == prof)
            act.triggered.connect(lambda checked=False, p=prof: self.owner.apply_remote_mode(True, profile=p))
        menu.addAction('Stop Work', self.worker.stop_work)
        menu.addAction('Resume work', self.worker.resume_work)
        menu.addSeparator()
        menu.addAction('Hide Atlas', self.hide_companion)
        self.menu_open = True
        try:
            menu.exec(self.mapToGlobal(self.face.rect().bottomLeft() + self.face.pos()))
        finally:
            self.menu_open = False

    def work_menu(self):
        from .overview_ui import work_rows
        menu = QMenu(self)
        for row in work_rows(self.worker):
            if row['id'] == 'main':
                continue
            action = menu.addAction(row['title'] + ' · ' + row['state'])
            def selected(checked=False, cid=row['id']):
                self.owner.open_conversation(cid)
                self.show_harness()
            action.triggered.connect(selected)
        if not menu.actions():
            menu.addAction('No side conversations').setEnabled(False)
        menu.addSeparator()
        menu.addAction('Overview', lambda: (self.owner.tabs.setCurrentIndex(8), self.show_harness()))
        menu.exec(self.mapToGlobal(self.rect().bottomLeft()))

    def hideEvent(self, event):
        if self.player:
            self.player.stop()
        self.motion_timer.stop()
        self.physics_timer.stop()
        if not self._ducked_hidden:
            self.awareness_timer.stop()
        self.pip_timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event):
        self.hide_companion()
        event.ignore()

    def shutdown(self):
        if self.closed:
            return True
        if not self.panel.save_draft():
            return False
        self.save_position()
        self.closed = True
        self.panel.shutting_down = True
        self.state_timer.stop()
        self.hover_timer.stop()
        self.motion_timer.stop()
        self.physics_timer.stop()
        self.awareness_timer.stop()
        self.pip_timer.stop()
        self.hotkey_filter.unregister()
        self.bubble.dismiss()
        self.spotlight.clear()
        if self.player:
            self.player.stop()
        self.panel.hide()
        self.panel.draft_timer.stop()
        self.panel.stop_transcript_refresh()
        self.hide()
        return True
