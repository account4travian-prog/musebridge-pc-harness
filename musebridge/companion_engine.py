"""Companion behavioral settings, Win32 desktop probe, and motion/awareness engine."""
from __future__ import annotations

from dataclasses import dataclass
import ctypes
import math
import os
import time


COMPANION_MODES = ('parked', 'copilot', 'live')
PLAYFULNESS_LEVELS = ('focused', 'cozy', 'playful')

DEFAULT_COMPANION_SETTINGS = {
    'mode': 'copilot',
    'playfulness': 'cozy',
    'dodge_cursor': True,
    'perch_windows': True,
    'follow_monitor': True,
    'duck_fullscreen': True,
    'ghost_click_through': False,
    'look_here_hotkey': True,
    'look_here_wiggle': True,
    'auto_live_on_voice': True,
    'agency_enabled': True,
    'min_size': 80,
    'max_size': 224,
}


def normalize_companion_settings(raw: dict | None) -> dict:
    """Validate and clamp companion settings against safe owner bounds."""
    data = dict(DEFAULT_COMPANION_SETTINGS)
    if isinstance(raw, dict):
        for key in DEFAULT_COMPANION_SETTINGS:
            if key in raw:
                data[key] = raw[key]
    if data['mode'] not in COMPANION_MODES:
        data['mode'] = DEFAULT_COMPANION_SETTINGS['mode']
    if data['playfulness'] not in PLAYFULNESS_LEVELS:
        data['playfulness'] = DEFAULT_COMPANION_SETTINGS['playfulness']
    for key in (
        'dodge_cursor',
        'perch_windows',
        'follow_monitor',
        'duck_fullscreen',
        'ghost_click_through',
        'look_here_hotkey',
        'look_here_wiggle',
        'auto_live_on_voice',
        'agency_enabled',
    ):
        data[key] = bool(data[key])
    try:
        min_size = int(data['min_size'])
    except (TypeError, ValueError):
        min_size = DEFAULT_COMPANION_SETTINGS['min_size']
    try:
        max_size = int(data['max_size'])
    except (TypeError, ValueError):
        max_size = DEFAULT_COMPANION_SETTINGS['max_size']
    min_size = max(64, min(144, min_size))
    max_size = max(max(144, min_size + 16), min(280, max_size))
    data['min_size'] = min_size
    data['max_size'] = max_size
    return data


def get_companion_settings(catalog) -> dict:
    """Return normalized companion settings from catalog preferences."""
    stored = catalog.preference('companion_settings', default=None)
    return normalize_companion_settings(stored if isinstance(stored, dict) else None)


def set_companion_settings(catalog, updates: dict) -> dict:
    """Merge, validate, and persist companion settings."""
    if not isinstance(updates, dict):
        raise ValueError('Companion settings update must be an object')
    merged = get_companion_settings(catalog)
    merged.update(updates)
    normalized = normalize_companion_settings(merged)
    catalog.preference('companion_settings', normalized)
    return normalized


def companion_agency_enabled(catalog) -> bool:
    """Return True only when owner permits Atlas self-control and companion is not parked."""
    settings = get_companion_settings(catalog)
    return bool(settings['agency_enabled'] and settings['mode'] != 'parked')


@dataclass(frozen=True, slots=True)
class RectBox:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left + 1)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top + 1)

    @property
    def center(self) -> tuple[int, int]:
        return ((self.left + self.right) // 2, (self.top + self.bottom) // 2)

    def contains(self, x: int, y: int, margin: int = 0) -> bool:
        return (
            (self.left - margin) <= x <= (self.right + margin)
            and (self.top - margin) <= y <= (self.bottom + margin)
        )


SHELL_WINDOW_CLASSES = frozenset({
    'Progman',
    'WorkerW',
    'Shell_TrayWnd',
    'Shell_SecondaryTrayWnd',
    'NotifyIconOverflowWindow',
    'Windows.UI.Core.CoreWindow',
    'TaskListThumbnailWnd',
    'MultitaskingViewFrame',
})
WS_CAPTION = 0x00C00000
GWL_STYLE = -16
QUNS_RUNNING_D3D_FULL_SCREEN = 3
QUNS_PRESENTATION_MODE = 4


def is_fullscreen_candidate(
    class_name: str,
    is_own_process: bool,
    window_rect: tuple[int, int, int, int],
    monitor_rect: tuple[int, int, int, int],
    style: int = 0,
    notification_state: int | None = None,
) -> bool:
    """Return True only for genuine external fullscreen games/apps, never desktop shell or titled windows."""
    if is_own_process or class_name in SHELL_WINDOW_CLASSES:
        return False
    if notification_state in (QUNS_RUNNING_D3D_FULL_SCREEN, QUNS_PRESENTATION_MODE):
        return True
    covers_monitor = all(abs(a - b) <= 2 for a, b in zip(window_rect, monitor_rect))
    if not covers_monitor:
        return False
    return (int(style) & WS_CAPTION) != WS_CAPTION


@dataclass(frozen=True, slots=True)
class WindowInfo:
    hwnd: int
    title: str
    rect: RectBox
    is_fullscreen: bool
    is_own_process: bool
    window_class: str = ''


@dataclass(frozen=True, slots=True)
class DesktopSnapshot:
    cursor: tuple[int, int]
    idle_ms: int
    screens: list[RectBox]
    available_screens: list[RectBox]
    foreground: WindowInfo | None
    now: float


def _qt_rect_to_box(rect) -> RectBox:
    return RectBox(int(rect.left()), int(rect.top()), int(rect.right()), int(rect.bottom()))


class DesktopProbe:
    """Safe, read-only desktop geometry and foreground window probe."""

    def __init__(self):
        self._user32 = None
        self._kernel32 = None
        self._dwmapi = None
        self._shell32 = None
        if os.name == 'nt':
            try:
                from ctypes import wintypes

                user32 = ctypes.WinDLL('user32')
                user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
                user32.MonitorFromWindow.restype = wintypes.HMONITOR
                self._user32 = user32
                self._kernel32 = ctypes.WinDLL('kernel32')
                try:
                    self._dwmapi = ctypes.WinDLL('dwmapi')
                except (AttributeError, OSError):
                    self._dwmapi = None
                try:
                    self._shell32 = ctypes.WinDLL('shell32')
                except (AttributeError, OSError):
                    self._shell32 = None
            except (AttributeError, OSError):
                self._user32 = None

    def snapshot(self, qt_screens=None, own_pid: int | None = None) -> DesktopSnapshot:
        now = time.monotonic()
        screens: list[RectBox] = []
        avail: list[RectBox] = []
        if qt_screens:
            for scr in qt_screens:
                screens.append(_qt_rect_to_box(scr.geometry()))
                avail.append(_qt_rect_to_box(scr.availableGeometry()))
        if not avail:
            fallback = RectBox(0, 0, 1919, 1039)
            screens = [RectBox(0, 0, 1919, 1079)]
            avail = [fallback]

        cursor = avail[0].center
        idle_ms = 0
        fg: WindowInfo | None = None

        if os.name == 'nt' and self._user32 is not None:
            try:
                from ctypes import wintypes

                class _POINT(ctypes.Structure):
                    _fields_ = [('x', wintypes.LONG), ('y', wintypes.LONG)]

                class _RECT(ctypes.Structure):
                    _fields_ = [(n, wintypes.LONG) for n in ('left', 'top', 'right', 'bottom')]

                class _MONITOR(ctypes.Structure):
                    _fields_ = [
                        ('size', wintypes.DWORD),
                        ('monitor', _RECT),
                        ('work', _RECT),
                        ('flags', wintypes.DWORD),
                    ]

                class _LASTINPUT(ctypes.Structure):
                    _fields_ = [('cbSize', wintypes.UINT), ('dwTime', wintypes.DWORD)]

                user32 = self._user32
                kernel32 = self._kernel32

                pt = _POINT()
                if user32.GetCursorPos(ctypes.byref(pt)):
                    cursor = (int(pt.x), int(pt.y))

                li = _LASTINPUT()
                li.cbSize = ctypes.sizeof(li)
                if user32.GetLastInputInfo(ctypes.byref(li)):
                    tick = kernel32.GetTickCount()
                    idle_ms = max(0, int((tick - li.dwTime) & 0xFFFFFFFF))

                hwnd = int(user32.GetForegroundWindow() or 0)
                if hwnd and user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
                    pid = wintypes.DWORD(0)
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    my_pid = own_pid if own_pid is not None else os.getpid()
                    is_own = int(pid.value) == int(my_pid)

                    cls_buf = ctypes.create_unicode_buffer(128)
                    user32.GetClassNameW(hwnd, cls_buf, len(cls_buf))
                    class_name = cls_buf.value

                    length = int(user32.GetWindowTextLengthW(hwnd))
                    title = ''
                    if length > 0:
                        buf = ctypes.create_unicode_buffer(min(length + 1, 256))
                        user32.GetWindowTextW(hwnd, buf, len(buf))
                        title = buf.value

                    rect = _RECT()
                    got_rect = False
                    if self._dwmapi is not None:
                        try:
                            if self._dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)) == 0:
                                got_rect = True
                        except (AttributeError, OSError):
                            pass
                    if not got_rect:
                        got_rect = bool(user32.GetWindowRect(hwnd, ctypes.byref(rect)))

                    if got_rect and rect.right > rect.left and rect.bottom > rect.top:
                        box = RectBox(int(rect.left), int(rect.top), int(rect.right) - 1, int(rect.bottom) - 1)
                        is_fs = False
                        mon = _MONITOR()
                        mon.size = ctypes.sizeof(mon)
                        hmon = user32.MonitorFromWindow(hwnd, 2)
                        if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(mon)):
                            raw = _RECT()
                            if user32.GetWindowRect(hwnd, ctypes.byref(raw)):
                                style = int(user32.GetWindowLongW(hwnd, GWL_STYLE))
                                quns = None
                                if self._shell32 is not None:
                                    try:
                                        state_val = ctypes.c_int(0)
                                        if self._shell32.SHQueryUserNotificationState(ctypes.byref(state_val)) == 0:
                                            quns = int(state_val.value)
                                    except (AttributeError, OSError):
                                        quns = None
                                is_fs = is_fullscreen_candidate(
                                    class_name,
                                    is_own,
                                    (raw.left, raw.top, raw.right, raw.bottom),
                                    (mon.monitor.left, mon.monitor.top, mon.monitor.right, mon.monitor.bottom),
                                    style=style,
                                    notification_state=quns,
                                )
                        fg = WindowInfo(
                            hwnd=hwnd,
                            title=title,
                            rect=box,
                            is_fullscreen=is_fs,
                            is_own_process=is_own,
                            window_class=class_name,
                        )
            except (OSError, AttributeError, ValueError):
                pass

        return DesktopSnapshot(
            cursor=cursor,
            idle_ms=idle_ms,
            screens=screens,
            available_screens=avail,
            foreground=fg,
            now=now,
        )


def _screen_for_point(point: tuple[int, int], available_screens: list[RectBox]) -> RectBox:
    x, y = point
    for box in available_screens:
        if box.contains(x, y):
            return box
    return available_screens[0]


def _clamp_xy(x: int, y: int, width: int, height: int, avail: RectBox) -> tuple[int, int]:
    cx = max(avail.left, min(int(x), avail.right - width + 1))
    cy = max(avail.top, min(int(y), avail.bottom - height + 1))
    return cx, cy


class CompanionEngine:
    """Smooth screen-aware motion, dodge, window perching, and fullscreen ducking state."""

    def __init__(self, initial_size: int = 144):
        self.pos_x: float = 0.0
        self.pos_y: float = 0.0
        self.target_x: float = 0.0
        self.target_y: float = 0.0
        self.has_target: bool = False
        self.current_size: float = float(initial_size)
        self.target_size: float = float(initial_size)
        self.facing_left: bool = False
        self.bounce_phase: float = 0.0
        self.bounce_amp: float = 0.0
        self.bounce_offset: float = 0.0
        self.ducked_fullscreen: bool = False
        self.manual_override_until: float = 0.0
        self.last_dodge_at: float = 0.0
        self.voice_saved_mode: str | None = None
        self.active_perch: str | None = None
        self.last_cursor: tuple[int, int] | None = None
        self.mood_override: tuple[str, float] | None = None

    @staticmethod
    def clamp_size(value: int, settings: dict) -> int:
        return max(int(settings['min_size']), min(int(settings['max_size']), int(value)))

    def sync_position(self, x: int, y: int) -> None:
        self.pos_x = float(x)
        self.pos_y = float(y)
        if not self.has_target:
            self.target_x = float(x)
            self.target_y = float(y)

    def notify_user_drag(self, x: int, y: int, now: float | None = None, *, playfulness: str = 'cozy') -> None:
        ts = time.monotonic() if now is None else float(now)
        self.pos_x = float(x)
        self.pos_y = float(y)
        self.target_x = float(x)
        self.target_y = float(y)
        self.has_target = False
        self.manual_override_until = ts + 12.0
        if playfulness != 'focused':
            self.trigger_bounce(4.0 if playfulness == 'cozy' else 7.0)

    def trigger_bounce(self, amplitude: float = 5.0) -> None:
        self.bounce_phase = 0.0
        self.bounce_amp = max(self.bounce_amp, float(amplitude))

    def set_target(self, x: int, y: int, *, face_toward_x: int | None = None) -> None:
        dx = float(x) - self.pos_x
        if face_toward_x is not None:
            self.facing_left = face_toward_x < (x + 70)
        elif abs(dx) > 6.0:
            self.facing_left = dx < 0
        self.target_x = float(x)
        self.target_y = float(y)
        self.has_target = True

    def set_target_size(self, px: int, settings: dict) -> int:
        clamped = self.clamp_size(px, settings)
        self.target_size = float(clamped)
        return clamped

    def step_physics(self, dt: float = 0.05) -> tuple[int, int, int, float, bool]:
        """Advance smooth glide, resize, and settle bounce.

        Returns `(x, y, size, bounce_offset, moving)`.
        """
        alpha = 1.0 - math.exp(-10.0 * max(0.01, min(0.25, dt)))
        moving = False
        if self.has_target:
            dx = self.target_x - self.pos_x
            dy = self.target_y - self.pos_y
            if abs(dx) < 0.8 and abs(dy) < 0.8:
                self.pos_x = self.target_x
                self.pos_y = self.target_y
                self.has_target = False
            else:
                self.pos_x += dx * alpha
                self.pos_y += dy * alpha
                moving = True

        ds = self.target_size - self.current_size
        if abs(ds) < 0.6:
            self.current_size = self.target_size
        else:
            self.current_size += ds * alpha
            moving = True

        if self.bounce_amp > 0.15:
            self.bounce_phase += dt * 14.0
            self.bounce_offset = -abs(math.sin(self.bounce_phase)) * self.bounce_amp
            self.bounce_amp *= math.exp(-5.0 * dt)
            moving = True
        else:
            self.bounce_amp = 0.0
            self.bounce_offset = 0.0

        return (
            round(self.pos_x),
            round(self.pos_y),
            round(self.current_size),
            self.bounce_offset,
            moving,
        )

    def evaluate(
        self,
        snapshot: DesktopSnapshot,
        settings: dict,
        *,
        widget_size: tuple[int, int],
        busy_interacting: bool = False,
        any_chat_working: bool = False,
    ) -> dict:
        """Compute desired companion reaction for this desktop snapshot."""
        w, h = int(widget_size[0]), int(widget_size[1])
        avail_list = snapshot.available_screens or [RectBox(0, 0, 1919, 1039)]
        fg = snapshot.foreground

        duck = bool(
            settings.get('duck_fullscreen', True)
            and fg is not None
            and fg.is_fullscreen
            and not fg.is_own_process
        )
        self.ducked_fullscreen = duck
        if duck:
            self.last_cursor = snapshot.cursor
            return {
                'duck': True,
                'target': None,
                'facing_left': None,
                'ambient_mood': None,
                'perch': None,
            }

        ambient_mood: str | None = None
        if any_chat_working:
            ambient_mood = 'working'
        elif snapshot.idle_ms > 90_000 and settings.get('playfulness', 'cozy') != 'focused':
            ambient_mood = 'sleeping'

        mode = settings.get('mode', 'copilot')
        if mode == 'parked' or busy_interacting or snapshot.now < self.manual_override_until:
            self.last_cursor = snapshot.cursor
            return {
                'duck': False,
                'target': None,
                'facing_left': None,
                'ambient_mood': ambient_mood,
                'perch': self.active_perch,
            }

        cx, cy = snapshot.cursor
        cursor_moved = self.last_cursor is not None and (
            abs(cx - self.last_cursor[0]) + abs(cy - self.last_cursor[1]) >= 4
        )
        self.last_cursor = snapshot.cursor

        cur_x, cur_y = round(self.pos_x), round(self.pos_y)
        cur_box = RectBox(cur_x, cur_y, cur_x + w - 1, cur_y + h - 1)
        cursor_screen = _screen_for_point(snapshot.cursor, avail_list)
        widget_screen = _screen_for_point(cur_box.center, avail_list)

        target: tuple[int, int] | None = None
        perch_kind: str | None = self.active_perch
        facing_left: bool | None = None

        # 2A. Active Dodge & Yield when cursor gets close while user is actively working.
        if (
            settings.get('dodge_cursor', True)
            and snapshot.idle_ms < 2_500
            and cursor_moved
            and (snapshot.now - self.last_dodge_at) >= 1.2
            and cur_box.contains(cx, cy, margin=28)
        ):
            pad = 24
            candidates = [
                (cursor_screen.left + pad, cursor_screen.top + pad),
                (cursor_screen.right - w - pad, cursor_screen.top + pad),
                (cursor_screen.left + pad, cursor_screen.bottom - h - pad),
                (cursor_screen.right - w - pad, cursor_screen.bottom - h - pad),
            ]
            clamped = [_clamp_xy(tx, ty, w, h, cursor_screen) for tx, ty in candidates]
            best = max(
                clamped,
                key=lambda pt: (pt[0] + w // 2 - cx) ** 2 + (pt[1] + h // 2 - cy) ** 2,
            )
            self.last_dodge_at = snapshot.now
            self.active_perch = 'dodge'
            target = best
            facing_left = cx < (best[0] + w // 2)
            return {
                'duck': False,
                'target': target,
                'facing_left': facing_left,
                'ambient_mood': ambient_mood,
                'perch': 'dodge',
            }

        # Avoid overriding an in-flight scripted travel unless changing monitor/dodging.
        if self.has_target:
            return {
                'duck': False,
                'target': None,
                'facing_left': None,
                'ambient_mood': ambient_mood,
                'perch': self.active_perch,
            }

        # 2B. Window Perching on foreground window top edge / titlebar (or taskbar).
        if settings.get('perch_windows', True) and mode in ('copilot', 'live'):
            if (
                fg is not None
                and not fg.is_own_process
                and not fg.is_fullscreen
                and fg.rect.width >= 320
                and fg.rect.height >= 160
            ):
                fg_screen = _screen_for_point(fg.rect.center, avail_list)
                # Leave room for min/max/close buttons at top-right.
                px = fg.rect.right - w - 150
                if px < fg.rect.left + 16:
                    px = fg.rect.left + max(16, (fg.rect.width - w) // 2)
                py = fg.rect.top - int(h * 0.72)
                if py < fg_screen.top:
                    # Top of window is flush with screen top: nest safely in top-right safe area.
                    py = fg_screen.top + 8
                tx, ty = _clamp_xy(px, py, w, h, fg_screen)
                if not RectBox(tx, ty, tx + w - 1, ty + h - 1).contains(cx, cy, margin=24):
                    if abs(tx - cur_x) > 18 or abs(ty - cur_y) > 18:
                        target = (tx, ty)
                        perch_kind = 'window'
                        facing_left = fg.rect.center[0] < (tx + w // 2)
                        self.active_perch = 'window'
                        return {
                            'duck': False,
                            'target': target,
                            'facing_left': facing_left,
                            'ambient_mood': ambient_mood,
                            'perch': 'window',
                        }

        # 2C. Multi-monitor following.
        if settings.get('follow_monitor', True) and widget_screen != cursor_screen:
            tx, ty = _clamp_xy(
                cursor_screen.right - w - 24,
                cursor_screen.bottom - h - 24,
                w,
                h,
                cursor_screen,
            )
            self.active_perch = 'monitor'
            return {
                'duck': False,
                'target': (tx, ty),
                'facing_left': cx < (tx + w // 2),
                'ambient_mood': ambient_mood,
                'perch': 'monitor',
            }

        return {
            'duck': False,
            'target': None,
            'facing_left': None,
            'ambient_mood': ambient_mood,
            'perch': perch_kind,
        }
