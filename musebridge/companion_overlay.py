"""Non-focus-stealing thought bubbles and click-through visual spotlights for Atlas."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import Qt, QPoint, QRect, QRectF, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QLabel, QPushButton, QHBoxLayout, QVBoxLayout, QWidget


class ThoughtBubble(QWidget):
    """Frameless speech/thought bubble or dismissible sticky note anchored near Atlas."""

    def __init__(self, parent=None):
        super().__init__(
            parent,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.kind = 'bubble'
        self.dark = True
        self._text = ''

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 14)
        root.setSpacing(4)

        self._header = QWidget(self)
        hdr = QHBoxLayout(self._header)
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(6)
        self._title = QLabel('Atlas Note', self._header)
        self._title.setStyleSheet('font-weight: 700; font-size: 11px;')
        self._close_btn = QPushButton('✕', self._header)
        self._close_btn.setFixedSize(18, 18)
        self._close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_btn.clicked.connect(self.dismiss)
        self._close_btn.setStyleSheet(
            'QPushButton{border:0;border-radius:9px;font-size:10px;background:rgba(128,128,128,0.18);}'
            'QPushButton:hover{background:rgba(128,128,128,0.34);}'
        )
        hdr.addWidget(self._title)
        hdr.addStretch(1)
        hdr.addWidget(self._close_btn)
        root.addWidget(self._header)

        self._body = QLabel('', self)
        self._body.setWordWrap(True)
        self._body.setMaximumWidth(248)
        self._body.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self._body)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)

    @property
    def text(self) -> str:
        return self._text

    def show_near(
        self,
        anchor_rect: QRect,
        available: QRect,
        text: str,
        *,
        kind: str = 'bubble',
        duration_s: float = 5.0,
        dark: bool = True,
    ) -> None:
        clean = ' '.join((text or '').split())[:220]
        if not clean:
            self.dismiss()
            return
        self._timer.stop()
        self.kind = 'sticky' if kind == 'sticky' else 'bubble'
        self.dark = bool(dark)
        self._text = clean
        self._header.setVisible(self.kind == 'sticky')
        if self.kind == 'sticky':
            fg = '#fef3c7' if self.dark else '#3f2e08'
            title_fg = '#fbbf24' if self.dark else '#92400e'
        else:
            fg = '#f1f5f9' if self.dark else '#1e293b'
            title_fg = fg
        self._title.setStyleSheet(f'font-weight:700;font-size:11px;color:{title_fg};background:transparent;')
        self._body.setStyleSheet(f'font-size:12px;line-height:1.35;color:{fg};background:transparent;')
        self._body.setText(clean)
        self.adjustSize()
        sz = self.sizeHint()
        w = max(132, min(276, sz.width()))
        h = max(42, sz.height())
        self.resize(w, h)

        x = anchor_rect.center().x() - w // 2
        y = anchor_rect.top() - h - 6
        if y < available.top() + 6:
            y = anchor_rect.bottom() + 6
        x = max(available.left() + 6, min(x, available.right() - w - 6))
        y = max(available.top() + 6, min(y, available.bottom() - h - 6))
        self.move(x, y)
        self.show()
        self.raise_()
        self.update()
        if self.kind == 'bubble':
            ms = max(1000, min(15000, int(float(duration_s) * 1000)))
            self._timer.start(ms)

    def dismiss(self) -> None:
        self._timer.stop()
        self.hide()

    def mousePressEvent(self, event):
        self.dismiss()
        event.accept()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(2, 2, -2, -6)
        if self.kind == 'sticky':
            fill = QColor('#292214') if self.dark else QColor('#fef9c3')
            border = QColor('#d97706') if self.dark else QColor('#f59e0b')
        else:
            fill = QColor('#151a24') if self.dark else QColor('#ffffff')
            border = QColor('#3b4a6b') if self.dark else QColor('#cbd5e1')
        fill.setAlpha(242)
        painter.setBrush(fill)
        painter.setPen(QPen(border, 1.25))
        painter.drawRoundedRect(rect, 12, 12)


class SpotlightOverlay(QWidget):
    """Click-through pulsing screen highlight ring that never touches or steals cursor/focus."""

    def __init__(self, parent=None):
        super().__init__(
            parent,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._label = ''
        self._color = QColor('#38bdf8')
        self._started_at = 0.0
        self._duration_s = 2.6
        self._pad = 26
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)

    def highlight(
        self,
        rect: QRect,
        *,
        label: str = '',
        duration_s: float = 2.6,
        color: str = '#38bdf8',
    ) -> None:
        self._timer.stop()
        self._label = (label or '').strip()[:60]
        self._color = QColor(color) if QColor(color).isValid() else QColor('#38bdf8')
        self._started_at = time.monotonic()
        self._duration_s = max(0.8, min(8.0, float(duration_s)))
        pad = self._pad
        top_extra = 24 if self._label else 0
        rw = max(48, min(900, int(rect.width())))
        rh = max(48, min(900, int(rect.height())))
        self.setGeometry(
            rect.left() - pad,
            rect.top() - pad - top_extra,
            rw + pad * 2,
            rh + pad * 2 + top_extra,
        )
        self.show()
        self.raise_()
        self._timer.start()
        self.update()

    def clear(self) -> None:
        self._timer.stop()
        self.hide()

    def _tick(self) -> None:
        elapsed = time.monotonic() - self._started_at
        if elapsed >= self._duration_s:
            self.clear()
            return
        self.update()

    def paintEvent(self, event):
        elapsed = max(0.0, time.monotonic() - self._started_at)
        progress = min(1.0, elapsed / max(0.1, self._duration_s))
        fade = 1.0 if progress < 0.72 else max(0.0, (1.0 - progress) / 0.28)
        pulse = 0.5 + 0.5 * math.sin(elapsed * 7.0)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        top_extra = 24 if self._label else 0
        pad = self._pad
        inner = QRectF(
            pad,
            pad + top_extra,
            max(10, self.width() - pad * 2),
            max(10, self.height() - pad * 2 - top_extra),
        )

        # Outer halo
        outer_color = QColor(self._color)
        outer_color.setAlpha(int((55 + 55 * pulse) * fade))
        painter.setPen(QPen(outer_color, 7.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(inner.adjusted(-4, -4, 4, 4), 16, 16)

        # Crisp core highlight ring
        core_color = QColor(self._color)
        core_color.setAlpha(int(230 * fade))
        painter.setPen(QPen(core_color, 2.4))
        fill_color = QColor(self._color)
        fill_color.setAlpha(int(24 * fade))
        painter.setBrush(fill_color)
        painter.drawRoundedRect(inner, 12, 12)

        if self._label:
            font = QFont('Segoe UI', 9, QFont.Weight.DemiBold)
            painter.setFont(font)
            fm = QFontMetrics(font)
            tw = fm.horizontalAdvance(self._label) + 18
            pill = QRectF(inner.left(), max(4.0, inner.top() - 26.0), min(self.width() - 8.0, tw), 20.0)
            pill_bg = QColor('#0f172a')
            pill_bg.setAlpha(int(232 * fade))
            painter.setBrush(pill_bg)
            painter.setPen(QPen(core_color, 1.0))
            painter.drawRoundedRect(pill, 10, 10)
            txt = QColor('#f8fafc')
            txt.setAlpha(int(245 * fade))
            painter.setPen(txt)
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, self._label)
