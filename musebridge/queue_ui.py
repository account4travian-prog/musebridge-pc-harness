"""User-owned queued requests; ambiguous sends remain visible and held."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QHeaderView,QWidget,QVBoxLayout,QHBoxLayout,QLabel,
    QTreeWidget,QTreeWidgetItem,QPlainTextEdit,QPushButton,QInputDialog)


DELIVERY_LABELS = {
    'pending': 'Pending', 'sending': 'Sending', 'acknowledged': 'Acknowledged',
    'unknown': 'Uncertain', 'cancelled': 'Cancelled',
}


def build_queue_page(w):
    page=QWidget();layout=QVBoxLayout(page);layout.setContentsMargins(28,22,28,16);layout.setSpacing(12)
    heading=QHBoxLayout()
    title=QLabel('Queued requests');title.setObjectName('panelTitle');heading.addWidget(title,1)
    from .inbox_ui import open_inbox
    w.queue_inbox=QPushButton('Local inbox…');w.queue_inbox.setObjectName('panelAction')
    w.queue_inbox.clicked.connect(lambda:open_inbox(w));heading.addWidget(w.queue_inbox)
    layout.addLayout(heading)
    w.queue_notice=QLabel();w.queue_notice.setObjectName('queueStatus');w.queue_notice.setWordWrap(True);layout.addWidget(w.queue_notice)
    w.queue_tree=QTreeWidget();w.queue_tree.setObjectName('workTable');w.queue_tree.setHeaderLabels(['Request','Delivery','Run']);w.queue_tree.setRootIsDecorated(False)
    w.queue_tree.setAlternatingRowColors(True)
    header=w.queue_tree.header()
    header.setStretchLastSection(False)
    header.setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
    header.setSectionResizeMode(1,QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(2,QHeaderView.ResizeMode.ResizeToContents)
    w.queue_tree.setAccessibleName('Queued requests');layout.addWidget(w.queue_tree,1)
    w.queue_detail=QPlainTextEdit();w.queue_detail.setObjectName('queueDetail');w.queue_detail.setReadOnly(True)
    w.queue_detail.setAccessibleName('Selected request details')
    w.queue_detail.setPlaceholderText('Select a request to read it.');w.queue_detail.setMaximumHeight(105);layout.addWidget(w.queue_detail)
    row=QHBoxLayout()
    w.queue_resume=QPushButton('Resume queue');w.queue_resume.setObjectName('panelAction')
    w.queue_resume.clicked.connect(lambda:resume_queue(w));row.addWidget(w.queue_resume)
    w.queue_hold=QPushButton('Hold queue');w.queue_hold.setObjectName('panelAction')
    w.queue_hold.clicked.connect(lambda:hold_queue(w));row.addWidget(w.queue_hold)
    row.addStretch()
    w.queue_edit=QPushButton('Edit pending');w.queue_edit.clicked.connect(lambda:edit_queue(w));row.addWidget(w.queue_edit)
    w.queue_cancel=QPushButton('Cancel pending');w.queue_cancel.clicked.connect(lambda:cancel_queue(w));row.addWidget(w.queue_cancel)
    w.queue_inbox.setEnabled(w.current_id!='main')
    w.queue_inbox.setToolTip('Local inbox needs a dedicated conversation' if w.current_id=='main' else '')
    layout.addLayout(row)
    w.queue_tree.currentItemChanged.connect(lambda *_:show_queue(w));w.queue_snapshot=None
    return page


def refresh_queue(w):
    w.queue_inbox.setEnabled(w.current_id!='main')
    w.queue_inbox.setToolTip('Local inbox needs a dedicated conversation' if w.current_id=='main' else '')
    rows=w.worker.queue.rows(w.current_id);enabled=w.current_id in w.worker.queue.enabled
    fingerprint=(w.current_id,rows,enabled)
    if fingerprint==w.queue_snapshot:return
    w.queue_snapshot=fingerprint
    current=w.queue_tree.currentItem();selected=current.data(0,Qt.ItemDataRole.UserRole)['id'] if current else None
    w.queue_tree.blockSignals(True);w.queue_tree.clear()
    for data in rows:
        label=data['text'].splitlines()[0][:110] if data['text'].strip() else data['filename'] or 'Image'
        item=QTreeWidgetItem([label,DELIVERY_LABELS[data['state']],(data['run_id'] or '')[:8]])
        item.setData(0,Qt.ItemDataRole.UserRole,data);w.queue_tree.addTopLevelItem(item)
        if data['id']==selected:w.queue_tree.setCurrentItem(item)
    if not w.queue_tree.currentItem() and rows:w.queue_tree.setCurrentItem(w.queue_tree.topLevelItem(0))
    w.queue_tree.blockSignals(False)
    w.queue_resume.setEnabled(w.current_id!='main' and not enabled)
    w.queue_hold.setEnabled(w.current_id!='main' and enabled)
    pending=sum(r['state']=='pending' for r in rows)
    sending=sum(r['state']=='sending' for r in rows)
    uncertain=sum(r['state']=='unknown' for r in rows)
    parts=['Queue enabled' if enabled else 'Queue held',f'{pending} pending']
    if sending:parts.append(f'{sending} sending')
    if uncertain:parts.append(f'{uncertain} uncertain. Check the conversation before resuming.')
    if not rows:parts.append('Use Queue in the composer to add a follow-up.')
    w.queue_notice.setText(' · '.join(parts))
    show_queue(w)


def show_queue(w):
    item=w.queue_tree.currentItem();data=item.data(0,Qt.ItemDataRole.UserRole) if item else None
    w.queue_detail.setPlainText((data['text']+('\n\nImage: '+data['filename'] if data['filename'] else '')) if data else '')
    for button in (w.queue_edit,w.queue_cancel):button.setEnabled(bool(data and data['state']=='pending'))


def resume_queue(w):
    try:w.worker.queue.resume(w.current_id);refresh_queue(w)
    except ValueError as exc:w.queue_notice.setText(str(exc))


def hold_queue(w):
    w.worker.queue.hold(w.current_id);refresh_queue(w)


def edit_queue(w):
    item=w.queue_tree.currentItem()
    if not item:return
    data=item.data(0,Qt.ItemDataRole.UserRole)
    text,ok=QInputDialog.getMultiLineText(w,'Edit queued request','Request:',data['text'])
    if ok and w.current_id==data['conversation_id']:
        try:w.worker.queue.edit(w.current_id,data['id'],text);refresh_queue(w)
        except ValueError as exc:w.queue_notice.setText(str(exc))


def cancel_queue(w):
    item=w.queue_tree.currentItem()
    if not item:return
    try:w.worker.queue.cancel(w.current_id,item.data(0,Qt.ItemDataRole.UserRole)['id']);refresh_queue(w)
    except ValueError as exc:w.queue_notice.setText(str(exc))
