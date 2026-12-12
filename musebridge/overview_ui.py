"""Persisted work overview and silent, opt-in attention indicators."""
import time
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QTreeWidget,
    QTreeWidgetItem,QCheckBox,QPushButton)


def work_rows(worker):
    conversations = worker.catalog.conversations()
    latest_runs = {}
    for row in worker.catalog.rows(
        'SELECT r.conversation_id, r.state, r.origin '
        'FROM runs r '
        'JOIN (SELECT conversation_id, MAX(created) AS mc FROM runs GROUP BY conversation_id) latest '
        'ON r.conversation_id = latest.conversation_id AND r.created = latest.mc'
    ):
        latest_runs[row['conversation_id']] = row

    queue_counts = {}
    for row in worker.catalog.rows(
        "SELECT conversation_id, state, COUNT(*) AS n "
        "FROM request_queue_v1 "
        "WHERE state IN ('pending','sending','unknown') "
        "GROUP BY conversation_id, state"
    ):
        counts = queue_counts.setdefault(row['conversation_id'], {})
        counts[row['state']] = row['n']

    links_by_cid = {}
    all_job_ids = []
    for row in worker.catalog.rows(
        'SELECT conversation_id, job_id FROM ('
        '  SELECT conversation_id, job_id, '
        '         ROW_NUMBER() OVER (PARTITION BY conversation_id ORDER BY rowid DESC) AS rn '
        '  FROM job_links'
        ') WHERE rn <= 100'
    ):
        links_by_cid.setdefault(row['conversation_id'], []).append(row['job_id'])
        all_job_ids.append(row['job_id'])

    job_states = {}
    unique_jobs = list(dict.fromkeys(all_job_ids))
    for offset in range(0, len(unique_jobs), 500):
        job_states.update(worker.router.jobs.states(unique_jobs[offset:offset + 500]))

    state_labels = {
        'sending': 'Sending',
        'acknowledged': 'Muse working',
        'remote_finished': 'Muse turn ended',
        'remote_reply_finished': 'Muse reply ended',
        'succeeded': 'Local tool finished',
        'failed': 'Failed',
        'interrupted': 'Paused',
        'unknown': 'Inspect uncertain outcome',
        'local': 'Local work',
    }
    rows = []
    for conversation in conversations:
        cid = conversation['id']
        run = latest_runs.get(cid)
        q = queue_counts.get(cid, {})
        active = sum(job_states.get(jid) in ('accepted', 'running') for jid in links_by_cid.get(cid, ()))
        uncertain = q.get('unknown', 0)
        state = 'Idle'
        if run:
            state = state_labels.get(run['state'], run['state'])
        if uncertain:
            state = 'Inspect uncertain send'
        elif active:
            state = 'Local jobs running'
        queued = q.get('pending', 0)
        rows.append({
            'id': cid,
            'title': conversation['title'],
            'state': state,
            'active_jobs': active,
            'queued': queued,
            'queue_mode': 'Enabled' if cid in worker.queue.enabled else 'Held',
            'goal': conversation['goal_state'],
        })
    return rows


def build_overview_page(w):
    page=QWidget();layout=QVBoxLayout(page);layout.setContentsMargins(28,22,28,16)
    title=QLabel('Work across conversations');title.setObjectName('panelTitle');layout.addWidget(title)
    w.overview_tree=QTreeWidget();w.overview_tree.setObjectName('workTable');w.overview_tree.setAlternatingRowColors(True)
    w.overview_tree.setHeaderLabels(['Conversation','Activity','Local jobs','Queued','Queue','Goal'])
    w.overview_tree.setRootIsDecorated(False);w.overview_tree.setAccessibleName('All conversation work');layout.addWidget(w.overview_tree,1)

    def open_selected(tab=0):
        item=w.overview_tree.currentItem()
        if item:
            cid=item.data(0,Qt.ItemDataRole.UserRole)
            w.open_conversation(cid)
            if w.current_id==cid:
                w.tabs.setCurrentIndex(tab)

    actions=QHBoxLayout()
    conversation=QPushButton('Open selected conversation');conversation.setObjectName('panelAction')
    conversation.clicked.connect(lambda:open_selected());actions.addWidget(conversation)
    queue=QPushButton('Open queue');queue.setObjectName('panelAction')
    queue.clicked.connect(lambda:open_selected(5));actions.addWidget(queue)
    review=QPushButton('Open run review');review.setObjectName('panelAction')
    review.clicked.connect(lambda:open_selected(3));actions.addWidget(review)
    actions.addStretch();layout.addLayout(actions)

    def update_actions(item,*unused):
        conversation.setEnabled(item is not None)
        dedicated=item is not None and item.data(0,Qt.ItemDataRole.UserRole)!='main'
        queue.setEnabled(dedicated)
        review.setEnabled(dedicated)

    w.overview_tree.currentItemChanged.connect(update_actions)
    w.overview_tree.itemActivated.connect(lambda *_:open_selected())
    update_actions(None)
    w.attention_enabled=QCheckBox('Show silent attention indicators for new finished or failed work')
    w.attention_enabled.setChecked(bool(w.worker.catalog.preference('attention_indicators',default=False)))
    w.attention_enabled.toggled.connect(lambda enabled:w.worker.catalog.preference('attention_indicators',enabled));layout.addWidget(w.attention_enabled)
    from .notifications import DesktopNotifications
    from .attention import AttentionTracker
    def open_notification(cid):
        if cid=='__overview__':w.tabs.setCurrentIndex(8)
        elif cid=='main':
            w.open_conversation(cid);return
        else:
            w.open_conversation(cid)
        # Only a deliberate notification click can raise the application.
        w.showNormal();w.raise_();w.activateWindow()
    w.desktop_notifier=DesktopNotifications(w,open_notification)
    w.desktop_attention=AttentionTracker(w.worker)
    w.desktop_notifications=QCheckBox('Silent desktop notifications while MuseBridge is open')
    w.desktop_notifications.setChecked(bool(w.worker.catalog.preference('desktop_notifications',default=False)))
    def desktop_changed(enabled):
        w.worker.catalog.preference('desktop_notifications',enabled);w.desktop_attention=AttentionTracker(w.worker)
        if not enabled:w.desktop_notifier.close()
    w.desktop_notifications.toggled.connect(desktop_changed);layout.addWidget(w.desktop_notifications)
    w.attention_label=QLabel('');w.attention_label.setWordWrap(True);layout.addWidget(w.attention_label)
    w._attention_since=time.time()
    return page


def refresh_overview(w):
    rows=work_rows(w.worker)
    if rows==getattr(w,'_overview_snapshot',None):
        return
    w._overview_snapshot=rows
    selected=w.overview_tree.currentItem();cid=selected.data(0,Qt.ItemDataRole.UserRole) if selected else w.current_id
    w.overview_tree.clear()
    for row in rows:
        item=QTreeWidgetItem([row['title'],row['state'],str(row['active_jobs']),str(row['queued']),row['queue_mode'],row['goal']]);item.setData(0,Qt.ItemDataRole.UserRole,row['id']);w.overview_tree.addTopLevelItem(item)
        if row['id']==cid:w.overview_tree.setCurrentItem(item)
    w.overview_tree.setColumnWidth(0,240);w.overview_tree.setColumnWidth(1,190)


def refresh_attention(w):
    if w.desktop_notifications.isChecked():
        notice=w.desktop_attention.poll()
        if notice and (not w.isActiveWindow() or notice['conversation_id']!=w.current_id):
            accepted=w.desktop_notifier.show(notice['conversation_id'],'MuseBridge work update','Work finished or needs inspection. Click to review it in MuseBridge.')
            if not accepted:w.handle_activity('Desktop notification was unavailable; inspect Overview. Windows may suppress notifications.')
    if not w.attention_enabled.isChecked():return
    rows=w.worker.catalog.rows("SELECT conversation_id,kind FROM events WHERE created>? AND kind IN ('run.remote_finished','run.remote_reply_finished','run.failed','run.unknown','hook.admission_unknown') ORDER BY seq DESC LIMIT 20",(w._attention_since,))
    if not rows:return
    w._attention_since=time.time()
    names=[]
    for row in rows:
        conversation=w.worker.catalog.conversation(row['conversation_id'])
        name=conversation['title']
        if name not in names:names.append(name)
    w.attention_label.setText('Work updated: '+', '.join(names[:4])+'. Open the conversation to inspect its result.')
    w.tabs.setTabText(8,'Overview •')
    if w.tabs.currentIndex()==8:w.tabs.setTabText(8,'Overview')
