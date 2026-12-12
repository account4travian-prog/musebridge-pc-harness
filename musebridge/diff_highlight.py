"""Readable unified diff colors for the Windows review surfaces."""
from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat, QTextDocument


METADATA_PREFIXES = (
    'diff --git ', 'index ', '--- ', '+++ ', 'new file mode ', 'deleted file mode ',
    'rename from ', 'rename to ', '\\ No newline at end of file',
)


class UnifiedDiffHighlighter(QSyntaxHighlighter):
    def __init__(self, document: QTextDocument, dark: bool = False):
        super().__init__(document)
        self._rules = []
        self.set_dark(dark)

    def set_dark(self, dark: bool) -> None:
        """Update unified diff colors for light or dark themes and rehighlight."""
        palette = (
            (METADATA_PREFIXES, '#93a0b8' if dark else '#566072'),
            ('@@', '#b5a7ff' if dark else '#514797'),
            ('+', '#63d49b' if dark else '#216344'),
            ('-', '#f28b92' if dark else '#9B3138'),
        )
        self._rules = []
        for prefix, color in palette:
            style = QTextCharFormat()
            style.setForeground(QColor(color))
            self._rules.append((prefix, style))
        self.rehighlight()

    def highlightBlock(self, text: str) -> None:
        for prefix, style in self._rules:
            if text.startswith(prefix):
                # QTextDocument positions count UTF-16 code units.
                self.setFormat(0, len(text.encode('utf-16-le')) // 2, style)
                return
