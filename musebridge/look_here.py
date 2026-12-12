"""'Look Here' cursor-wiggle detector, global hotkey filter, and focus region capture."""
from __future__ import annotations

import ctypes
from io import BytesIO
import math
import os
import sys
import time

from PIL import Image, ImageDraw
from PySide6.QtCore import QAbstractNativeEventFilter, QBuffer, QIODevice, QPoint
from PySide6.QtWidgets import QApplication

from .media import ImageAttachment, from_bytes


WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
VK_L = 0x4C
LOOK_HERE_HOTKEY_ID = 0xA71A


class WiggleDetector:
    """Detect deliberate localized rapid cursor wiggling without false triggers on normal work."""

    def __init__(
        self,
        *,
        window_s: float = 0.85,
        min_reversals: int = 4,
        min_step_px: int = 18,
        max_span_px: int = 340,
        min_travel_px: int = 160,
        cooldown_s: float = 4.0,
    ):
        self.window_s = window_s
        self.min_reversals = min_reversals
        self.min_step_px = min_step_px
        self.max_span_px = max_span_px
        self.min_travel_px = min_travel_px
        self.cooldown_s = cooldown_s
        self._samples: list[tuple[int, int, float]] = []
        self._last_trigger: float = -100.0

    def reset(self) -> None:
        self._samples.clear()

    def add_sample(self, x: int, y: int, now: float | None = None) -> tuple[int, int] | None:
        ts = time.monotonic() if now is None else float(now)
        if ts - self._last_trigger < self.cooldown_s:
            return None

        self._samples.append((int(x), int(y), ts))
        cutoff = ts - self.window_s
        while self._samples and self._samples[0][2] < cutoff:
            self._samples.pop(0)

        if len(self._samples) < 6:
            return None

        xs = [s[0] for s in self._samples]
        ys = [s[1] for s in self._samples]
        span_x = max(xs) - min(xs)
        span_y = max(ys) - min(ys)
        if span_x > self.max_span_px or span_y > self.max_span_px:
            return None

        travel = 0.0
        rev_x = 0
        rev_y = 0
        dir_x = 0
        dir_y = 0
        last_dx_x, last_dy_y = self._samples[0][0], self._samples[0][1]

        for i in range(1, len(self._samples)):
            px, py, _ = self._samples[i - 1]
            cx, cy, _ = self._samples[i]
            travel += math.hypot(cx - px, cy - py)

            dx = cx - last_dx_x
            if abs(dx) >= self.min_step_px:
                nd = 1 if dx > 0 else -1
                if dir_x and nd != dir_x:
                    rev_x += 1
                dir_x = nd
                last_dx_x = cx

            dy = cy - last_dy_y
            if abs(dy) >= self.min_step_px:
                nd = 1 if dy > 0 else -1
                if dir_y and nd != dir_y:
                    rev_y += 1
                dir_y = nd
                last_dy_y = cy

        if travel >= self.min_travel_px and max(rev_x, rev_y) >= self.min_reversals:
            self._last_trigger = ts
            centroid = (sum(xs) // len(xs), sum(ys) // len(ys))
            self._samples.clear()
            return centroid
        return None


class GlobalHotkeyFilter(QAbstractNativeEventFilter):
    """Listen for Windows Ctrl+Alt+L without grabbing window focus."""

    def __init__(self, callback):
        super().__init__()
        self.callback = callback
        self.registered = False
        self._installed_app = None

    def register(self, app=None) -> bool:
        if os.name != 'nt':
            return False
        qapp = app or QApplication.instance()
        if qapp is None or qapp.platformName() in ('offscreen', 'minimal'):
            return False
        if self.registered:
            return True
        try:
            user32 = ctypes.WinDLL('user32')
            ok = bool(user32.RegisterHotKey(None, LOOK_HERE_HOTKEY_ID, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_L))
            if ok:
                qapp.installNativeEventFilter(self)
                self._installed_app = qapp
                self.registered = True
            return ok
        except (AttributeError, OSError):
            return False

    def unregister(self) -> None:
        if self._installed_app is not None:
            try:
                self._installed_app.removeNativeEventFilter(self)
            except RuntimeError:
                pass
            self._installed_app = None
        if self.registered and os.name == 'nt':
            try:
                ctypes.WinDLL('user32').UnregisterHotKey(None, LOOK_HERE_HOTKEY_ID)
            except (AttributeError, OSError):
                pass
        self.registered = False

    def nativeEventFilter(self, event_type, message):
        if os.name == 'nt' and event_type in (b'windows_generic_MSG', b'windows_dispatcher_MSG'):
            try:
                from ctypes import wintypes

                class _MSG(ctypes.Structure):
                    _fields_ = [
                        ('hwnd', wintypes.HWND),
                        ('message', wintypes.UINT),
                        ('wParam', wintypes.WPARAM),
                        ('lParam', wintypes.LPARAM),
                        ('time', wintypes.DWORD),
                        ('pt_x', wintypes.LONG),
                        ('pt_y', wintypes.LONG),
                    ]

                msg = ctypes.cast(int(message), ctypes.POINTER(_MSG)).contents
                if msg.message == WM_HOTKEY and int(msg.wParam) == LOOK_HERE_HOTKEY_ID:
                    self.callback()
                    return True, 0
            except Exception:
                pass
        return False, 0


def annotate_focus_image(
    pil_image: Image.Image,
    focus_x_local: int,
    focus_y_local: int,
    *,
    label: str = 'Owner Focus',
) -> tuple[bytes, str, str]:
    """Draw a clean glowing focus ring at (focus_x_local, focus_y_local) and encode under 2 MiB."""
    img = pil_image.convert('RGBA')
    w, h = img.size
    scale = 1.0
    if max(w, h) > 1440:
        scale = 1440.0 / float(max(w, h))
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)

    fx = max(8, min(img.width - 8, int(focus_x_local * scale)))
    fy = max(8, min(img.height - 8, int(focus_y_local * scale)))

    overlay = Image.new('RGBA', img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    r_outer = max(24, min(52, int(min(img.width, img.height) * 0.08)))
    r_inner = max(12, r_outer - 12)

    draw.ellipse(
        [fx - r_outer - 3, fy - r_outer - 3, fx + r_outer + 3, fy + r_outer + 3],
        outline=(56, 189, 248, 95),
        width=6,
    )
    draw.ellipse(
        [fx - r_outer, fy - r_outer, fx + r_outer, fy + r_outer],
        outline=(56, 189, 248, 235),
        width=3,
    )
    draw.ellipse(
        [fx - r_inner, fy - r_inner, fx + r_inner, fy + r_inner],
        outline=(255, 255, 255, 190),
        width=1,
    )
    draw.line([(fx - 10, fy), (fx + 10, fy)], fill=(56, 189, 248, 235), width=2)
    draw.line([(fx, fy - 10), (fx, fy + 10)], fill=(56, 189, 248, 235), width=2)

    if label:
        tag = label[:32]
        tw = min(img.width - 12, len(tag) * 7 + 16)
        tx = max(6, min(img.width - tw - 6, fx - tw // 2))
        ty = max(6, fy - r_outer - 24)
        draw.rounded_rectangle([tx, ty, tx + tw, ty + 18], radius=9, fill=(15, 23, 42, 220), outline=(56, 189, 248, 200))
        draw.text((tx + 8, ty + 3), tag, fill=(248, 250, 252, 245))

    composited = Image.alpha_composite(img, overlay).convert('RGB')
    buf = BytesIO()
    composited.save(buf, format='PNG', optimize=True)
    data = buf.getvalue()
    if len(data) <= 1_850_000:
        return data, 'image/png', 'look-here.png'

    buf = BytesIO()
    composited.save(buf, format='JPEG', quality=86, optimize=True)
    return buf.getvalue(), 'image/jpeg', 'look-here.jpg'


def _grab_qscreen_pil(screen, crop_x: int, crop_y: int, crop_w: int, crop_h: int) -> Image.Image:
    geo = screen.geometry()
    lx = crop_x - geo.left()
    ly = crop_y - geo.top()
    pixmap = screen.grabWindow(0, lx, ly, crop_w, crop_h)
    qimg = pixmap.toImage()
    if qimg.isNull():
        raise RuntimeError('Screen grab returned an empty image')
    qbuf = QBuffer()
    qbuf.open(QIODevice.OpenModeFlag.WriteOnly)
    qimg.save(qbuf, 'PNG')
    return Image.open(BytesIO(bytes(qbuf.data())))


def capture_focus_region(
    cursor_x: int,
    cursor_y: int,
    *,
    radius: int = 320,
    window_title: str = '',
    screen=None,
    source_image: Image.Image | None = None,
) -> tuple[ImageAttachment, dict]:
    """Capture a bounded region centered around the cursor with a clear focus reticle."""
    if source_image is not None:
        crop_x = max(0, int(cursor_x) - radius)
        crop_y = max(0, int(cursor_y) - radius)
        w, h = source_image.size
        crop_r = min(w, crop_x + radius * 2)
        crop_b = min(h, crop_y + radius * 2)
        cropped = source_image.crop((crop_x, crop_y, crop_r, crop_b))
        focus_local = (int(cursor_x) - crop_x, int(cursor_y) - crop_y)
        crop_w, crop_h = cropped.size
    else:
        scr = screen or QApplication.screenAt(QPoint(int(cursor_x), int(cursor_y))) or QApplication.primaryScreen()
        if scr is None:
            raise RuntimeError('No display available for Look Here capture')
        geo = scr.geometry()
        crop_x = max(geo.left(), min(int(cursor_x) - radius, geo.right() - radius * 2 + 1))
        crop_y = max(geo.top(), min(int(cursor_y) - radius, geo.bottom() - radius * 2 + 1))
        crop_w = min(radius * 2, geo.width())
        crop_h = min(radius * 2, geo.height())
        cropped = _grab_qscreen_pil(scr, crop_x, crop_y, crop_w, crop_h)
        focus_local = (int(cursor_x) - crop_x, int(cursor_y) - crop_y)

    raw_bytes, mime, filename = annotate_focus_image(cropped, focus_local[0], focus_local[1])
    attachment = from_bytes(raw_bytes, mime, filename)

    win_desc = f' of window "{window_title[:80]}"' if window_title else ''
    caption = (
        f'Owner triggered "Look Here" pointing at screen coordinates ({cursor_x}, {cursor_y}){win_desc}. '
        'The cyan focus ring marks the exact area they are showing you.'
    )
    meta = {
        'cursor': (int(cursor_x), int(cursor_y)),
        'region': (crop_x, crop_y, crop_w, crop_h),
        'window_title': window_title,
        'caption': caption,
    }
    return attachment, meta
