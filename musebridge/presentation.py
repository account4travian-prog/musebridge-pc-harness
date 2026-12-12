"""Shared visual tokens, light/dark themes, and native widgets for the MuseBridge shell."""
import html
import re
from PySide6.QtCore import Qt, Signal, QByteArray
from PySide6.QtGui import QIcon, QPixmap, QPainter, QTextDocument
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QPlainTextEdit, QToolButton, QTreeWidget, QStyle, QStyleOptionViewItem

COLORS = {
    'canvas': '#ffffff', 'sidebar': '#f7f8fa', 'ink': '#20242b', 'muted': '#7a818f',
    'line': '#e8eaee', 'accent': '#5179e8', 'selection': '#e9eefb',
}

THEMES = {
    'light': {
        'bg': '#ffffff',
        'ink': '#20242b',
        'menubar_bg': '#f7f8fa',
        'menubar_ink': '#626b79',
        'menu_sel': '#e9eefb',
        'menu_border': '#e4e7ec',
        'sidebar_bg': '#f5f3fa',
        'brand_mark': '#514797',
        'section_ink': '#555d6f',
        'btn_hover': '#edf0f5',
        'btn_pressed': '#e3e8f1',
        'btn_disabled': '#afb6c2',
        'focus_border': '#6656a3',
        'surface': '#ffffff',
        'surface_alt': '#faf9fc',
        'surface_subtle': '#f8f7fb',
        'border': '#d6cfe5',
        'border_soft': '#e5e1eb',
        'border_header': '#edf0f3',
        'nav_sel': '#e7e0f5',
        'nav_hover': '#eeebf7',
        'accent': '#51418a',
        'accent_hover': '#40336e',
        'accent_disabled_bg': '#e8e1f3',
        'accent_disabled_ink': '#685c83',
        'status_bg': '#f0ebfa',
        'status_ink': '#403669',
        'action_bg': '#faf8fd',
        'action_hover': '#eee9f8',
        'stop_border': '#ead5d1',
        'stop_ink': '#833c35',
        'stop_hover': '#f9ece9',
        'remote_active_bg': '#e8f5ef',
        'remote_active_border': '#86c5a8',
        'remote_active_ink': '#1e6b48',
        'muted': '#5b6475',
        'tab_ink': '#566072',
        'tab_sel': '#514797',
        'tab_line': '#6252a0',
        'sel_bg': '#dce6ff',
        'scroll': '#d5d9e0',
        'splitter': '#f0f1f4',
        'inspector_bg': '#faf9fd',
    },
    'dark': {
        'bg': '#13151c',
        'ink': '#e6eaf3',
        'menubar_bg': '#181b24',
        'menubar_ink': '#b0b9cc',
        'menu_sel': '#2b3145',
        'menu_border': '#2d3344',
        'sidebar_bg': '#171a23',
        'brand_mark': '#9f8ef7',
        'section_ink': '#98a2b8',
        'btn_hover': '#252a38',
        'btn_pressed': '#2e3446',
        'btn_disabled': '#586074',
        'focus_border': '#8b7cf6',
        'surface': '#1b1f2a',
        'surface_alt': '#171a24',
        'surface_subtle': '#1f2431',
        'border': '#32384b',
        'border_soft': '#282d3d',
        'border_header': '#232837',
        'nav_sel': '#2c2745',
        'nav_hover': '#222634',
        'accent': '#7462d9',
        'accent_hover': '#8676e6',
        'accent_disabled_bg': '#29263d',
        'accent_disabled_ink': '#7f789e',
        'status_bg': '#26213d',
        'status_ink': '#d0c5ff',
        'action_bg': '#222634',
        'action_hover': '#2d3245',
        'stop_border': '#5c3335',
        'stop_ink': '#f29b94',
        'stop_hover': '#3a2224',
        'remote_active_bg': '#183429',
        'remote_active_border': '#327858',
        'remote_active_ink': '#7ae0b0',
        'muted': '#98a2b8',
        'tab_ink': '#9da7bd',
        'tab_sel': '#b5a7ff',
        'tab_line': '#8b7cf6',
        'sel_bg': '#324166',
        'scroll': '#3a4154',
        'splitter': '#242937',
        'inspector_bg': '#161922',
    },
}


def build_style(theme='light') -> str:
    """Return the Qt stylesheet for the requested light or dark theme."""
    t = THEMES.get(theme, THEMES['light'])
    return f'''
QMainWindow,QDialog {{ background:{t['bg']}; color:{t['ink']}; }}
QWidget {{ font-family:"Segoe UI"; font-size:13px; color:{t['ink']}; }}
QMenuBar {{ background:{t['menubar_bg']}; padding:3px 10px; color:{t['menubar_ink']}; }}
QMenuBar::item {{ padding:5px 10px; background:transparent; }}
QMenuBar::item:selected,QMenu::item:selected {{ background:{t['menu_sel']}; border-radius:5px; }}
QMenu {{ background:{t['surface']}; border:1px solid {t['menu_border']}; padding:6px; color:{t['ink']}; }}
QMenu::item {{ padding:8px 24px 8px 12px; border-radius:5px; }}
QFrame#sidebar {{ background:{t['sidebar_bg']}; border:0; }}
QFrame#inspector {{ background:{t['inspector_bg']}; border-left:1px solid {t['border_soft']}; }}
QFrame#inspectorCard {{ background:{t['surface']}; border:1px solid {t['border_soft']}; border-radius:10px; }}
QLabel#brand {{ font-size:21px; font-weight:700; color:{t['ink']}; }}
QLabel#brandMark {{ font-size:28px; color:{t['brand_mark']}; }}
QLabel#section {{ color:{t['section_ink']}; font-size:12px; font-weight:600; }}
QPushButton,QToolButton {{ background:transparent; border:0; border-radius:7px; padding:7px 10px; color:{t['ink']}; }}
QPushButton:hover,QToolButton:hover {{ background:{t['btn_hover']}; }}
QPushButton:pressed,QToolButton:pressed {{ background:{t['btn_pressed']}; }}
QPushButton:disabled,QToolButton:disabled {{ color:{t['btn_disabled']}; }}
QPushButton:focus,QToolButton:focus {{ border:1px solid {t['focus_border']}; }}
QPushButton#newChat {{ background:{t['surface']}; border:1px solid {t['border']}; padding:10px; font-weight:600; }}
QPushButton#newChat:hover {{ border-color:{t['focus_border']}; background:{t['action_hover']}; }}
QPushButton#allWork {{ text-align:left; padding:8px 10px; color:{t['tab_sel']}; font-weight:600; }}
QTreeWidget#navigation {{ background:transparent; border:0; outline:0; selection-background-color:{t['nav_sel']}; selection-color:{t['ink']}; }}
QTreeWidget#navigation::item {{ min-height:32px; border-radius:7px; padding:1px 6px; }}
QTreeWidget#navigation::item:selected {{ background:{t['nav_sel']}; }}
QTreeWidget#navigation::item:hover:!selected {{ background:{t['nav_hover']}; }}
QLineEdit {{ border:1px solid {t['border_soft']}; border-radius:7px; padding:7px 9px; background:{t['surface']}; color:{t['ink']}; selection-background-color:{t['sel_bg']}; }}
QLineEdit#search {{ background:{t['surface']}; border:1px solid {t['border']}; padding:8px 10px; }}
QLineEdit:focus,QPlainTextEdit#planEditor:focus {{ border:1px solid {t['focus_border']}; }}
QFrame#header {{ border:0; border-bottom:1px solid {t['border_header']}; background:{t['bg']}; }}
QLabel#title {{ font-size:17px; font-weight:650; color:{t['ink']}; }}
QLabel#panelTitle {{ font-size:19px; font-weight:650; color:{t['ink']}; }}
QLabel#subtitle {{ color:{t['muted']}; font-size:12px; }}
QLabel#runStatus {{ color:{t['tab_sel']}; background:{t['status_bg']}; border-radius:7px; padding:6px 8px; font-size:12px; font-weight:600; }}
QLabel#queueStatus {{ color:{t['status_ink']}; background:{t['status_bg']}; border-radius:8px; padding:8px 11px; font-size:13px; }}
QLabel#emptyTitle {{ font-size:25px; font-weight:600; letter-spacing:-0.4px; color:{t['ink']}; }}
QLabel#emptyHint {{ color:{t['muted']}; font-size:13px; }}
QTextBrowser#transcript {{ border:0; background:{t['bg']}; color:{t['ink']}; selection-background-color:{t['sel_bg']}; }}
QFrame#composer {{ background:{t['surface']}; border:1px solid {t['border']}; border-radius:14px; }}
QPlainTextEdit#composerInput {{ background:transparent; border:0; padding:0; font-size:14px; color:{t['ink']}; selection-background-color:{t['sel_bg']}; }}
QPushButton#send {{ background:{t['accent']}; color:white; font-weight:650; border:1px solid transparent; border-radius:8px; padding:0 8px; }}
QPushButton#send:hover {{ background:{t['accent_hover']}; }}
QPushButton#send:focus {{ border-color:{t['focus_border']}; }}
QPushButton#send:disabled {{ background:{t['accent_disabled_bg']}; color:{t['accent_disabled_ink']}; }}
QPushButton#queueDraft,QPushButton#panelAction {{ border:1px solid {t['border']}; background:{t['action_bg']}; font-weight:600; }}
QPushButton#queueDraft:hover,QPushButton#panelAction:hover {{ background:{t['action_hover']}; }}
QPushButton#queueDraft:focus,QPushButton#panelAction:focus {{ border-color:{t['focus_border']}; }}
QPushButton#queueDraft:disabled,QPushButton#panelAction:disabled {{ background:{t['surface_alt']}; color:{t['btn_disabled']}; border-color:{t['border_soft']}; }}
QPushButton#stopWork {{ border:1px solid {t['stop_border']}; color:{t['stop_ink']}; font-weight:600; }}
QPushButton#stopWork:hover {{ background:{t['stop_hover']}; }}
QPushButton#stopWork:focus {{ border-color:{t['stop_ink']}; }}
QPushButton#remoteMode {{ border:1px solid {t['border']}; background:{t['action_bg']}; font-weight:600; font-size:12px; }}
QPushButton#remoteMode:hover {{ background:{t['action_hover']}; }}
QPushButton#remoteMode[remoteActive="true"] {{ background:{t['remote_active_bg']}; border-color:{t['remote_active_border']}; color:{t['remote_active_ink']}; }}
QToolButton#scope {{ color:{t['muted']}; font-size:12px; }}
QLabel#footer {{ color:{t['muted']}; font-size:11px; }}
QLabel#notice {{ color:{t['muted']}; font-size:12px; }}
QTabBar::tab {{ background:transparent; border:0; border-bottom:2px solid transparent; padding:10px 5px 9px; margin-right:4px; color:{t['tab_ink']}; }}
QTabBar::tab:selected {{ color:{t['tab_sel']}; border-bottom:2px solid {t['tab_line']}; }}
QTabBar::tab:hover {{ color:{t['ink']}; }}
QTreeWidget#activity {{ border:0; background:{t['bg']}; alternate-background-color:{t['surface_alt']}; color:{t['ink']}; }}
QTreeWidget#workTable {{ border:1px solid {t['border_soft']}; background:{t['surface']}; alternate-background-color:{t['surface_alt']}; selection-background-color:{t['nav_sel']}; selection-color:{t['ink']}; color:{t['ink']}; }}
QTreeWidget#workTable::item {{ min-height:29px; padding:2px 8px; }}
QHeaderView::section {{ background:{t['surface_subtle']}; border:0; border-bottom:1px solid {t['border_soft']}; padding:8px 10px; color:{t['tab_ink']}; }}
QPlainTextEdit#queueDetail {{ border:1px solid {t['border_soft']}; border-radius:8px; background:{t['surface_alt']}; padding:8px; color:{t['ink']}; }}
QPlainTextEdit#reviewText {{ border:1px solid {t['border_soft']}; border-radius:8px; background:{t['surface']}; padding:8px; font-family:Consolas; color:{t['ink']}; }}
QTextBrowser#planPreview {{ border:1px solid {t['border_soft']}; border-radius:8px; background:{t['surface']}; padding:12px; color:{t['ink']}; }}
QPlainTextEdit#planEditor {{ border:1px solid {t['border_soft']}; border-radius:8px; background:{t['surface_alt']}; padding:10px; color:{t['ink']}; }}
QComboBox {{ border:1px solid {t['border_soft']}; border-radius:6px; padding:6px 9px; background:{t['surface']}; color:{t['ink']}; }}
QComboBox QAbstractItemView {{ background:{t['surface']}; color:{t['ink']}; selection-background-color:{t['nav_sel']}; }}
QListWidget#paletteList {{ border:1px solid {t['border']}; border-radius:8px; background:{t['surface']}; color:{t['ink']}; outline:0; }}
QListWidget#paletteList::item {{ padding:7px 10px; border-radius:6px; }}
QListWidget#paletteList::item:selected {{ background:{t['nav_sel']}; color:{t['ink']}; }}
QScrollBar:vertical {{ background:transparent; width:8px; margin:3px 0; }}
QScrollBar::handle:vertical {{ background:{t['scroll']}; border-radius:4px; min-height:35px; }}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{ height:0; }}
QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {{ background:none; }}
QSplitter::handle {{ background:{t['splitter']}; width:1px; }}
'''


STYLE = build_style('light')

PATHS = {
    'plus': 'M12 5v14M5 12h14',
    'chat': 'M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-5 3V6a2 2 0 0 1 1-2Z',
    'folder': 'M3 7V5h7l2 2h9v12H3Z',
    'search': 'M16 16l5 5M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0Z',
    'plan': 'M9 5h11M9 12h11M9 19h11M3 5h1M3 12h1M3 19h1',
    'activity': 'M3 12h4l3-8 4 16 3-8h4',
    'more': 'M5 12h.01M12 12h.01M19 12h.01',
    'sidebar': 'M3 4h18v16H3ZM9 4v16',
    'mic': 'M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0ZM6 10v2a6 6 0 0 0 12 0v-2M12 18v4M8 22h8',
    'stop': 'M6 6h12v12H6Z',
    'copy': 'M8 8h12v13H8ZM4 16V3h12',
    'settings': 'M4 7h16M4 17h16M8 4v6M16 14v6',
    'arrow': 'M5 12h14M13 6l6 6-6 6',
    'export': 'M12 16V3M7 8l5-5 5 5M4 15v6h16v-6',
    'attach': 'M8 13l7-7a3 3 0 0 1 4 4l-9 9a5 5 0 0 1-7-7l9-9M6 15l8-8',
}


def icon(name, color='#7a818f', size=18):
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24"><path d="{PATHS[name]}" fill="none" stroke="{color}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


def tool_button(label, symbol, callback, parent=None):
    button = QToolButton(parent)
    button.setIcon(icon(symbol))
    button.setToolTip(label)
    button.setAccessibleName(label)
    button.clicked.connect(callback)
    return button


class Composer(QPlainTextEdit):
    sendRequested = Signal()
    imagePasted = Signal(object)

    def insertFromMimeData(self, source):
        if source.hasImage():
            self.imagePasted.emit(source.imageData())
        else:
            super().insertFromMimeData(source)

    def keyPressEvent(self, event):
        completer = getattr(self, 'completer', None)
        if completer and completer.handle_key_press(event):
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            if not event.modifiers() & (Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier):
                self.sendRequested.emit()
                event.accept()
                return
        super().keyPressEvent(event)


class NavigationTree(QTreeWidget):
    def drawBranches(self, painter, rect, index):
        # Groups stay expanded; omit native branch chrome in this flat sidebar.
        pass

    def drawRow(self, painter, option, index):
        option = QStyleOptionViewItem(option)
        option.state &= ~QStyle.StateFlag.State_HasFocus
        super().drawRow(painter, option, index)


def markdown_fragment(text):
    # Strip arbitrary user-provided HTML/images before parsing Markdown.
    document = QTextDocument()
    text = re.sub(r'!\[([^\]]*)\]\([^)]*\)', r'[Image: \1]', text)
    document.setMarkdown(
        text,
        QTextDocument.MarkdownFeature.MarkdownDialectGitHub | QTextDocument.MarkdownFeature.MarkdownNoHTML,
    )
    rendered = document.toHtml()
    return rendered.split('<body', 1)[-1].split('>', 1)[-1].rsplit('</body>', 1)[0]
