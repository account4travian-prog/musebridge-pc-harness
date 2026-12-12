"""MB-46 page panel (MB-P3): a business profile's local pages in a side window next to its chat.

Only pages served on this PC are allowed: http on 127.0.0.1 or localhost, any port. Every navigation and every
request the page makes is checked, so a page cannot pull in or move to an outside address. The panel list is the
preference `panels:<profile id>`: [{"title": "...", "url": "http://127.0.0.1:PORT/page"}].
"""
import json
from urllib.parse import urlsplit

KEY = 'panels:'
LOCAL_HOSTS = {'127.0.0.1', 'localhost'}


def allowed(url):
    try:
        parts = urlsplit(str(url))
    except ValueError:
        return False
    if parts.scheme in ('data', 'blob', 'about'):
        return parts.scheme != 'data'          # about:blank and blob: from a local page; never data: URLs
    return parts.scheme == 'http' and parts.hostname in LOCAL_HOSTS and not parts.username and not parts.password


def panels(catalog):
    out = []
    for row in catalog.rows("SELECT key, value FROM preferences WHERE key LIKE ?", (KEY + '%',)):
        try:
            entries = json.loads(row['value'])
        except ValueError:
            continue
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, dict) and isinstance(entry.get('title'), str) and allowed(entry.get('url')):
                out.append({'profile': row['key'][len(KEY):], 'title': entry['title'][:60], 'url': entry['url']})
    return out


def build_panel(parent, catalog):
    """A dock widget with one tab per allowed page, or None when no profile lists any page."""
    entries = panels(catalog)
    if not entries:
        return None
    from PySide6.QtCore import QUrl, Qt
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineUrlRequestInterceptor
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QDockWidget, QTabWidget

    class LocalOnly(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info):
            if not allowed(info.requestUrl().toString()):
                info.block(True)

    class Page(QWebEnginePage):
        def acceptNavigationRequest(self, url, kind, main_frame):
            return allowed(url.toString())

        def createWindow(self, kind):
            return None                         # no pop-up windows

    profile = QWebEngineProfile('MuseBridgePagePanel', parent)
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
    interceptor = LocalOnly(profile)
    profile.setUrlRequestInterceptor(interceptor)
    dock = QDockWidget('Business pages', parent)
    dock.setObjectName('BusinessPagesDock')
    tabs = QTabWidget(dock)
    dock.setWidget(tabs)
    dock.interceptor = interceptor              # keep a reference for the widget's life
    dock._pages_loaded = False

    def _populate_tabs(visible=True):
        if not visible or dock._pages_loaded:
            return
        dock._pages_loaded = True
        for entry in entries:
            view = QWebEngineView(tabs)
            view.setPage(Page(profile, view))
            view.setUrl(QUrl(entry['url']))
            tabs.addTab(view, entry['title'])

    dock.visibilityChanged.connect(_populate_tabs)
    parent.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
    dock.hide()                                 # shown from the View menu or Settings; Chromium tabs load lazily when opened
    return dock
