"""Review the selected run's file changes, checks and command output."""
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSplitter,
    QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .run_review import RUN_STATES, review_jobs, review_runs, verification_label
from .shell_output import shape_output
from .diff_highlight import UnifiedDiffHighlighter

DATA = Qt.ItemDataRole.UserRole


def review_table(headers, name):
    tree = QTreeWidget()
    tree.setObjectName('workTable')
    tree.setHeaderLabels(headers)
    tree.setAlternatingRowColors(True)
    tree.setRootIsDecorated(False)
    tree.setAccessibleName(name)
    return tree


def review_text(name, placeholder):
    text = QPlainTextEdit()
    text.setObjectName('reviewText')
    text.setReadOnly(True)
    text.setAccessibleName(name)
    text.setPlaceholderText(placeholder)
    return text


def build_changes_page(w):
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(28, 18, 28, 14)
    layout.setSpacing(8)
    heading = QHBoxLayout()
    title = QLabel('Run review')
    title.setObjectName('panelTitle')
    heading.addWidget(title)
    w.review_run = QComboBox()
    w.review_run.setAccessibleName('Run to review')
    w.review_run.setMinimumContentsLength(22)
    w.review_run.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    heading.addWidget(w.review_run, 1)
    layout.addLayout(heading)

    w.review_summary = QLabel()
    w.review_summary.setObjectName('queueStatus')
    w.review_summary.setWordWrap(True)
    layout.addWidget(w.review_summary)
    panels = QTabWidget()
    layout.addWidget(panels, 1)

    files = QSplitter(Qt.Orientation.Vertical)
    w.changes_tree = review_table(['File', 'Change'], 'Tracked file changes')
    files.addWidget(w.changes_tree)
    w.change_diff = review_text('Selected file diff', 'Select a tracked file to inspect its diff.')
    w.diff_highlighter = UnifiedDiffHighlighter(w.change_diff.document())
    files.addWidget(w.change_diff)
    files.setSizes([130, 255])
    panels.addTab(files, 'Files')

    jobs = QSplitter(Qt.Orientation.Vertical)
    w.review_jobs = review_table(['Job', 'State', 'Exit code'], 'Commands for selected run')
    jobs.addWidget(w.review_jobs)
    w.review_output = review_text('Selected command output', 'Select a command to see its output.')
    jobs.addWidget(w.review_output)
    jobs.setSizes([130, 255])
    panels.addTab(jobs, 'Commands')

    row = QHBoxLayout()
    w.change_notice = QLabel()
    w.change_notice.setObjectName('subtitle')
    w.change_notice.setTextFormat(Qt.TextFormat.PlainText)
    w.change_notice.setWordWrap(True)
    row.addWidget(w.change_notice, 1)
    w.restore_button = QPushButton('Restore selected edit')
    w.restore_button.setObjectName('panelAction')
    w.restore_button.setEnabled(False)
    w.restore_button.setToolTip('Restore only if the current file still matches the captured after state.')
    w.restore_button.clicked.connect(lambda: restore_change(w))
    row.addWidget(w.restore_button)
    layout.addLayout(row)
    def show_file_controls(index):
        w.change_notice.setVisible(index==0)
        w.restore_button.setVisible(index==0)
    panels.currentChanged.connect(show_file_controls)
    w.review_run.currentIndexChanged.connect(lambda *_: refresh_changes(w))
    w.changes_tree.currentItemChanged.connect(lambda *_: show_change(w))
    w.review_jobs.currentItemChanged.connect(lambda *_: show_job(w))
    w.change_snapshot = None
    return page


def select_run(w, cid, runs):
    options = (cid, tuple((run['id'], run['state']) for run in runs))
    if options != getattr(w, '_review_options', None):
        old = getattr(w, '_review_options', None)
        selected = w.review_run.currentData() if old and old[0] == cid else None
        w._review_options = options
        w.review_run.blockSignals(True)
        w.review_run.clear()
        w.review_run.addItem('Latest run', None)
        for run in runs:
            time = datetime.fromtimestamp(run['created']).strftime('%b %d, %H:%M:%S')
            state = RUN_STATES.get(run['state'], run['state'])
            w.review_run.addItem(f"{time} · {state} · {run['id'][:8]}", run['id'])
        w.review_run.setCurrentIndex(max(0, w.review_run.findData(selected)))
        w.review_run.blockSignals(False)
    active = w.review_run.currentData()
    if active:
        return next((run for run in runs if run['id'] == active), None)
    project = w.worker.router.catalog.conversation(cid)['project_id']
    return next((run for run in runs if run['project_id'] == project), runs[0] if runs else None)


def shadow_edits(w, cid, run_id):
    router = w.worker.router
    snapshot = router.catalog.rows(
        'SELECT state, note, start_tree, end_tree FROM shadow_runs_v1 WHERE conversation_id=? AND run_id=?',
        (cid, run_id),
    )
    key = (cid, run_id, snapshot, router.catalog.conversation(cid)['project_id'])
    cached = getattr(w, '_review_shadow', None)
    if cached and cached[0] == key:
        return cached[1]
    try:
        result = router.shadow.review(cid, run_id, include_diff=False) or {}
    except (OSError, RuntimeError, ValueError) as error:
        result = {'note': str(error)}
    w._review_shadow = (key, result)
    return result


def refresh_changes(w):
    cid = w.current_id
    router = w.worker.router
    run = select_run(w, cid, review_runs(router, cid))
    if run:
        run_id = run['id']
        feedback = router.finish_line.summary(cid, run_id)
        direct = router.checkpoints.list(cid, run_id)['edits']
        shadow = shadow_edits(w, cid, run_id)
        direct_paths = {item['path'] for item in direct}
        edits = [
            {**item, 'edit_id': 'shadow:' + run_id + ':' + item['path'], 'state': 'finished'}
            for item in shadow.get('edits', []) if item['path'] not in direct_paths
        ] + direct
        jobs = review_jobs(router, cid, run_id)
        label = f"{RUN_STATES.get(run['state'], run['state'])} · {verification_label(feedback)}"
        w.review_summary.setToolTip(shadow.get('note', ''))
    else:
        run_id, edits, jobs, feedback = None, [], [], {}
        label = 'Send a request or make a tracked edit to review its run.'
        w.review_summary.setToolTip('')
    w.review_summary.setText(label)

    policy = router.execution.policy(cid)
    file_snapshot = (cid, run_id, edits, feedback.get('unverified_changes'), policy)
    if file_snapshot != w.change_snapshot:
        w.change_snapshot = file_snapshot
        current = w.changes_tree.currentItem()
        selected = current.data(0, DATA)['edit_id'] if current else None
        w.changes_tree.blockSignals(True)
        w.changes_tree.clear()
        for data in edits:
            state = 'Restored' if data['restored'] else data['change_kind'].capitalize()
            item = QTreeWidgetItem([data['path'], state])
            item.setToolTip(0, data['path'])
            item.setData(0, DATA, {**data, 'unverified_changes': feedback.get('unverified_changes', 0)})
            w.changes_tree.addTopLevelItem(item)
            if data['edit_id'] == selected:
                w.changes_tree.setCurrentItem(item)
        if edits and not w.changes_tree.currentItem():
            w.changes_tree.setCurrentItem(w.changes_tree.topLevelItem(0))
        w.changes_tree.blockSignals(False)
        w.changes_tree.setColumnWidth(0, 300)
        show_change(w)

    job_snapshot = (cid, run_id, jobs)
    if job_snapshot != getattr(w, '_review_job_snapshot', None):
        w._review_job_snapshot = job_snapshot
        current = w.review_jobs.currentItem()
        selected = current.data(0, DATA) if current else None
        w.review_jobs.blockSignals(True)
        w.review_jobs.clear()
        for job in jobs:
            exit_code = '' if job['exit_code'] is None else str(job['exit_code'])
            item = QTreeWidgetItem([job['job_id'][:8], job['state'].capitalize(), exit_code])
            item.setData(0, DATA, job['job_id'])
            w.review_jobs.addTopLevelItem(item)
            if job['job_id'] == selected:
                w.review_jobs.setCurrentItem(item)
        if jobs and not w.review_jobs.currentItem():
            w.review_jobs.setCurrentItem(w.review_jobs.topLevelItem(0))
        w.review_jobs.blockSignals(False)
        show_job(w)


def show_change(w):
    item = w.changes_tree.currentItem()
    if not item:
        w.change_diff.clear()
        w.restore_button.setEnabled(False)
        w.change_notice.setText('No tracked file edits for this run.')
        return
    data = item.data(0, DATA)
    if data['state'] != 'finished':
        w.change_diff.clear()
        w.change_notice.setText('The edit was interrupted before its after snapshot was recorded.')
        w.restore_button.setEnabled(False)
        return
    router = w.worker.router
    try:
        if data.get('source') == 'shadow_git':
            snapshot = router.shadow.review(w.current_id, data['run_id'], data['path'])
            if not snapshot or not snapshot['edits']:
                raise ValueError('The tracked diff is unavailable for this file.')
            detail = snapshot['edits'][0]
            diff = detail['diff']
            data['restored'] = detail['restored']
            if data['restored']:
                item.setText(1,'Restored')
        else:
            diff = router.checkpoints.diff(w.current_id, data['edit_id'])['diff']
    except (KeyError, OSError, RuntimeError, ValueError) as error:
        diff = str(error)
        w.change_diff.setPlainText(diff)
        w.change_notice.setText(data['path'])
        w.restore_button.setEnabled(False)
        return
    w.change_diff.setPlainText(diff)
    w.change_notice.setText(('Restored · ' if data['restored'] else '') + data['path'] +
                            (' · request has unchecked changes' if data.get('unverified_changes') else ''))
    policy = router.execution.policy(w.current_id)
    run = router.execution.run(w.current_id, data['run_id'])
    project = router.catalog.conversation(w.current_id)['project_id']
    can_restore = (project is not None and run['project_id'] == project and policy['profile'] != 'read_only'
                   and not policy['paused'] and not data['restored'] and data['change_kind'] != 'unchanged')
    w.restore_button.setEnabled(can_restore)


def show_job(w):
    item = w.review_jobs.currentItem()
    if not item:
        w.review_output.clear()
        w.review_output.setPlaceholderText('No command jobs are linked to this run.')
        return
    preview = w.worker.router.jobs.preview(item.data(0, DATA))
    text = shape_output(preview['head'], preview['tail'], preview['omitted_chars'])['output']
    if not (preview['head'] or preview['tail']):
        code = preview['exit_code']
        text = f'No output captured ({preview["state"]}).' if code is None else f'No output captured (exit {code}).'
    w.review_output.setPlainText(text)


def restore_change(w):
    item = w.changes_tree.currentItem()
    if not item:
        return
    data = item.data(0, DATA)
    cid = w.current_id
    params = ({'run': data['run_id'], 'path': data['path']} if data.get('source') == 'shadow_git'
              else {'edit_id': data['edit_id']})
    result = w.worker.router.call('change.restore', {'conversation_id': cid, **params}, expected_conversation_id=cid)
    if result['ok']:
        w._review_shadow = None
        w.change_snapshot = None
        previous = w.review_run.findData(data['run_id'])
        if previous >= 0:
            w.review_run.setCurrentIndex(previous)
        refresh_changes(w)
        w.handle_activity('Restored tracked edit: ' + data['path'])
    else:
        w.change_notice.setText(result['error']['message'])
        w.handle_activity('Restore refused: ' + result['error']['message'])
