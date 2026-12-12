"""Transcript rendering shared by dedicated chats and the Main companion."""
import html
import re
from urllib.parse import quote

from PySide6.QtCore import QTimer


STREAM_REFRESH_MS = 40
_TAG_RE = re.compile(r'<[^>]+>')
_PRE_RE = re.compile(r'(<pre\b[^>]*>)(.*?)(</pre>)', re.DOTALL | re.IGNORECASE)


def _strip_html(raw: str) -> str:
    return html.unescape(_TAG_RE.sub('', raw)).strip('\n')


class ChatPresentation:
    def show_message(self, identifier, role, text):
        previous = self.rows.get(identifier)
        row = (role, text[:65536])
        if role == 'Muse' and row == previous:
            return
        self.rows[identifier] = row
        while len(self.rows) > 256:
            self.rows.popitem(last=False)
        if previous and role == previous[0] == 'Muse' and row[1].startswith(previous[1]):
            # Keep the first fragment immediate and group updates to that reply.
            timer = getattr(self, '_stream_timer', None)
            if timer is None:
                timer = self._stream_timer = QTimer(self)
                timer.setSingleShot(True)
                timer.setInterval(STREAM_REFRESH_MS)
                timer.timeout.connect(self.render_messages)
            if not timer.isActive():
                timer.start()
        else:
            if role == 'You':
                getattr(self, '_chat_fragments', {}).pop(identifier, None)
                self.load_attachment()
            self.render_messages()

    def stop_transcript_refresh(self):
        timer = getattr(self, '_stream_timer', None)
        if timer is not None:
            timer.stop()

    def confirm_manual_draft(self, cid, text):
        if cid == self.current_id:
            self.load_attachment()
            if self.input.toPlainText() == text:
                self.input.clear()

    def _inline_activity_html(self, dark: bool) -> str:
        cid = getattr(self, 'current_id', 'main')
        if cid == 'main' or not hasattr(self, 'worker') or not hasattr(self, 'tabs'):
            return ''
        catalog = getattr(self.worker, 'catalog', None)
        if catalog is None:
            return ''
        runs = catalog.rows(
            "SELECT id,state,origin,created FROM runs WHERE conversation_id=? AND origin!='tool' ORDER BY created DESC LIMIT 1",
            (cid,),
        )
        if not runs:
            runs = catalog.rows(
                'SELECT id,state,origin,created FROM runs WHERE conversation_id=? ORDER BY created DESC LIMIT 1',
                (cid,),
            )
        if not runs:
            return ''
        run = runs[0]
        calls = catalog.rows(
            'SELECT tool,state,created,finished,error_code FROM tool_calls WHERE run_id=? AND conversation_id=? ORDER BY created DESC LIMIT 8',
            (run['id'], cid),
        )
        if not calls:
            return ''
        card_bg = '#1b1f2a' if dark else '#f8f7fc'
        card_border = '#2d3344' if dark else '#e2dced'
        muted = '#98a2b8' if dark else '#5b6475'
        accent = '#a698ff' if dark else '#514797'
        ok_color = '#63d49b' if dark else '#216344'
        err_color = '#f28b92' if dark else '#9B3138'
        run_label = {
            'sending': 'Sending', 'acknowledged': 'Muse working', 'remote_finished': 'Turn finished',
            'remote_reply_finished': 'Reply finished', 'succeeded': 'Completed', 'failed': 'Failed',
            'interrupted': 'Paused', 'unknown': 'Inspect outcome', 'local': 'Local tool',
        }.get(run['state'], run['state'])
        rows_html = []
        for call in reversed(calls):
            st = call['state']
            st_color = ok_color if st == 'succeeded' else err_color if st in ('failed', 'unknown') else accent
            dur = ''
            if call['finished'] is not None and call['created'] is not None:
                elapsed = max(0.0, float(call['finished']) - float(call['created']))
                dur = f' · {elapsed:.1f}s' if elapsed >= 0.1 else ' · <0.1s'
            err = f" ({html.escape(call['error_code'])})" if call['error_code'] else ''
            rows_html.append(
                f'<div style="margin:3px 0;font-size:12px;">'
                f'<code>{html.escape(call["tool"])}</code> '
                f'<span style="color:{st_color};font-weight:600;">{html.escape(st)}</span>'
                f'<span style="color:{muted};">{html.escape(dur + err)}</span></div>'
            )
        return (
            f'<div style="margin-top:16px;padding:10px 14px;background:{card_bg};'
            f'border:1px solid {card_border};border-radius:10px;">'
            f'<div style="font-size:12px;font-weight:650;color:{accent};margin-bottom:6px;">'
            f'Latest run activity · {html.escape(run_label)}</div>'
            + ''.join(rows_html)
            + f'<div style="margin-top:8px;font-size:11px;color:{muted};">'
            f'<a href="muse-tab:changes">View diffs</a> · '
            f'<a href="muse-tab:activity">Full activity</a> · '
            f'<a href="muse-tab:terminal">Terminal</a></div></div>'
        )

    def _inject_code_copy_bars(self, markup: str, dark: bool) -> str:
        self._code_blocks = []
        bar_bg = '#252a38' if dark else '#eaedf4'
        bar_ink = '#b8c2d8' if dark else '#566072'

        def replace(match):
            open_tag, inner, close_tag = match.groups()
            idx = len(self._code_blocks)
            self._code_blocks.append(_strip_html(inner))
            header = (
                f'<div style="background:{bar_bg};color:{bar_ink};padding:3px 10px;'
                f'font-size:11px;text-align:right;border-radius:6px 6px 0 0;margin-top:8px;">'
                f'<a href="muse-copy:{idx}" style="color:{bar_ink};text-decoration:none;font-weight:600;">Copy</a></div>'
            )
            return header + open_tag + inner + close_tag

        return _PRE_RE.sub(replace, markup)

    def render_messages(self, force_scroll=False):
        from .presentation import markdown_fragment
        self.stop_transcript_refresh()
        dark = getattr(self, 'ui_theme', 'light') == 'dark'
        bar = self.chat.verticalScrollBar()
        position = bar.value()
        at_bottom = bar.maximum() - position < 45
        previous = {} if force_scroll or getattr(self, '_rendered_theme', None) != dark else getattr(self, '_chat_fragments', {})
        self._rendered_theme = dark
        fragments = {}
        you_color = '#98a2b8' if dark else '#566072'
        muse_color = '#a698ff' if dark else '#514797'
        for identifier, row in self.rows.items():
            cached = previous.get(identifier)
            if cached is not None and cached[0] == row:
                fragments[identifier] = cached
                continue
            role, text = row
            body = markdown_fragment(text)
            attachment = self.worker.attachments.metadata(self.current_id, identifier) if role == 'You' else None
            if attachment:
                body += '<p><a href="muse-image:' + quote(identifier, safe='') + '">Image: ' + html.escape(attachment['filename']) + '</a></p>'
            color = you_color if role == 'You' else muse_color
            fragments[identifier] = (
                row,
                '<div style="margin-top:24px;margin-bottom:30px;"><p style="color:' + color
                + ';font-size:11px;font-weight:600;">' + html.escape(role) + '</p>' + body + '</div>',
            )
        self._chat_fragments = fragments
        blocks = self._inject_code_copy_bars(''.join(block for _, block in fragments.values()), dark)
        activity_card = self._inline_activity_html(dark)
        body_color = '#e6eaf3' if dark else '#262c36'
        pre_bg = '#1b1f2a' if dark else '#f4f6fa'
        code_color = '#9ec5ff' if dark else '#3f557d'
        link_color = '#86a9ff' if dark else '#5179e8'
        heading_color = '#f0f3fa' if dark else '#242b38'
        self.chat.setHtml(
            f'<html><head><style>body {{font-family:"Segoe UI";font-size:14px;color:{body_color};}} '
            f'p {{line-height:150%;margin-top:5px;margin-bottom:12px;}} '
            f'pre {{background:{pre_bg};white-space:pre-wrap;padding:8px 10px;margin-top:0;border-radius:0 0 6px 6px;}} '
            f'code {{font-family:Consolas;font-size:13px;color:{code_color};}} '
            f'a {{color:{link_color};}} '
            f'h1,h2,h3 {{color:{heading_color};}} </style></head><body>'
            + blocks + activity_card + '</body></html>'
        )
        self.fit_transcript()
        if hasattr(self, 'chat_stack'):
            self.chat_stack.setCurrentIndex(0 if (self.rows or activity_card) else 1)
        bar.setValue(bar.maximum() if force_scroll or at_bottom else min(position, bar.maximum()))

    def fit_transcript(self):
        if not hasattr(self, 'chat'):
            return
        frame = self.chat.document().rootFrame()
        fmt = frame.frameFormat()
        margin = max(28, (self.chat.viewport().width() - 800) // 2)
        fmt.setLeftMargin(margin)
        fmt.setRightMargin(margin)
        fmt.setTopMargin(10)
        fmt.setBottomMargin(24)
        frame.setFrameFormat(fmt)
