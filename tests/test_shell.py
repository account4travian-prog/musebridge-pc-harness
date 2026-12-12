import os
os.environ['QT_QPA_PLATFORM']='offscreen'
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from musebridge.app import Window,Worker
from musebridge.storage import Store
from musebridge.presentation import Composer


def app():return QApplication.instance() or QApplication([])


def test_composer_enter_sends_shift_enter_adds_line():
    application=app();editor=Composer();sent=[]
    editor.sendRequested.connect(lambda:sent.append(editor.toPlainText()))
    editor.setPlainText('hello');editor.moveCursor(editor.textCursor().MoveOperation.End)
    QTest.keyClick(editor,Qt.Key.Key_Return)
    assert sent==['hello'] and editor.toPlainText()=='hello'
    QTest.keyClick(editor,Qt.Key.Key_Return,Qt.KeyboardModifier.ShiftModifier)
    assert editor.toPlainText()=='hello\n'
    QTest.keyClick(editor,Qt.Key.Key_Return,Qt.KeyboardModifier.ControlModifier)
    assert sent==['hello','hello\n']
    editor.close()


def test_new_chat_keeps_workspace_draft_plan_and_can_archive(tmp_path):
    application=app();w=Window(Worker(Store(tmp_path)))
    try:
        project=w.worker.catalog.create_project('Example',tmp_path)
        c=w.worker.catalog.create_conversation('Original',project['id'])
        w.refresh_conversations(c['id']);w.switch_conversation()
        w.input.setPlainText('unfinished message')
        w.goal_editor.setText('A useful goal');w.plan_editor.setPlainText('Step one')
        w.new_conversation();new_id=w.current_id
        assert new_id!=c['id']
        assert w.worker.catalog.conversation(new_id)['project_id']==project['id']
        assert w.worker.catalog.draft(c['id'])=='unfinished message'
        assert w.worker.catalog.context(c['id'])['plan']=='Step one'
        w.search.setText('Original')
        assert not w.nav_items[c['id']].isHidden()
        assert w.nav_items[new_id].isHidden()
        w.worker.queue.add(new_id,'Do not send after archive')
        assert new_id in w.worker.queue.enabled
        w.search.clear();w.archive_conversation()
        assert w.current_id!='main' and w.current_id!=new_id
        assert new_id not in w.nav_items
        assert w.worker.catalog.conversation(new_id)['archived']==1
        assert new_id in w.worker.queue.held and new_id not in w.worker.queue.enabled
        w.worker.catalog.archive_conversation(new_id,False);w.refresh_conversations()
        assert new_id in w.nav_items
        assert new_id in w.worker.queue.held
    finally:w.close()


def test_stream_updates_preserve_reading_position(tmp_path):
    application=app();w=Window(Worker(Store(tmp_path)))
    try:
        w.show();application.processEvents()
        long_text='\n\n'.join('Paragraph '+str(i)+' with enough text to create a long conversation.' for i in range(150))
        w.show_message('answer','Muse',long_text);application.processEvents()
        bar=w.chat.verticalScrollBar();assert bar.maximum()>100
        position=bar.maximum()//3;bar.setValue(position)
        w.show_message('answer','Muse',long_text+'\n\nA new streamed paragraph.')
        QTest.qWait(100)
        assert 'A new streamed paragraph.' in w.chat.toPlainText()
        assert abs(bar.value()-position)<4
    finally:w.close()


def test_stream_burst_reuses_history_and_switch_discards_pending_render(tmp_path,monkeypatch):
    app()
    from musebridge import presentation
    w=Window(Worker(Store(tmp_path)))
    original=presentation.markdown_fragment
    calls=[]

    def markdown(text):
        calls.append(text)
        return original(text)

    monkeypatch.setattr(presentation,'markdown_fragment',markdown)
    try:
        w.show_message('prior','Muse','Previous reply')
        w.show_message('current','Muse','Start')
        calls.clear()
        for size in range(1,21):
            w.show_message('current','Muse','Start'+'!'*size)
        QTest.qWait(100)
        assert calls==['Start'+'!'*20]
        assert 'Previous reply' in w.chat.toPlainText()
        assert 'Start'+'!'*20 in w.chat.toPlainText()

        w.show_message('current','Muse','Start'+'!'*21)
        next_chat=w.worker.catalog.create_conversation('Next chat')['id']
        w.open_conversation(next_chat)
        QTest.qWait(100)
        assert not w.chat.toPlainText()
        assert calls==['Start'+'!'*20]
    finally:
        w.close()


def test_queue_controls_and_other_chat_state_preserve_draft(tmp_path):
    app()
    from PySide6.QtWidgets import QPushButton
    w=Window(Worker(Store(tmp_path)))
    try:
        first=w.current_id
        second=w.worker.catalog.create_conversation('Other chat')['id']
        queue=w.worker.queue
        w.refresh_conversations()
        queue.add(second,'Uncertain delivery')
        uncertain=queue.claim(second)
        queue.settle(second,uncertain['id'],'unknown')
        queue.add(second,'Still pending',resume=False)

        w.refresh_activity()
        assert w.tabs.currentIndex()==0
        assert w.nav_items[second].text(1)=='Check queue'
        assert w.nav_items[second].text(0)=='Other chat'
        w.input.setPlainText('My follow-up')
        assert w.queue_draft.isEnabled()
        w.queue_draft.click()
        assert queue.rows(first)[0]['text']=='My follow-up'
        assert w.tabs.tabText(5)=='Queue (1)'
        assert not w.input.toPlainText() and not w.queue_draft.isEnabled()
        w.input.setPlainText('Keep this draft')

        w.tabs.setCurrentIndex(8)
        items=w.overview_tree.findItems('Other chat',Qt.MatchFlag.MatchExactly)
        w.overview_tree.setCurrentItem(items[0])
        next(b for b in w.pages.widget(8).findChildren(QPushButton) if b.text()=='Open queue').click()
        assert w.current_id==second and w.tabs.currentIndex()==5
        assert '1 uncertain' in w.queue_notice.text()
        assert w.worker.catalog.draft(first)=='Keep this draft'
        assert queue.rows(second)[0]['state']=='unknown'
    finally:
        w.close()


def test_invalid_plan_keeps_editor_open_and_does_not_continue(tmp_path):
    application=app();w=Window(Worker(Store(tmp_path)))
    try:
        original_id=w.current_id
        w.worker.catalog.plan(original_id,text='Saved plan',goal='Saved goal')
        w.load_plan();w.plan_editor.setPlainText('x'*16001)
        calls=[];w.worker.run_goal=lambda:calls.append('run')
        w.save_and_continue_goal()
        assert not calls and w.plan_dirty
        assert w.worker.catalog.context(original_id)['plan']=='Saved plan'
        w.new_conversation()
        assert w.current_id==original_id and len(w.plan_editor.toPlainText())==16001
        assert not w.close()
        w.plan_editor.setPlainText('Corrected plan')
        assert w.close()
        assert not w.activity_timer.isActive() and not w.draft_timer.isActive()
    finally:
        if w.plan_dirty:w.plan_editor.setPlainText('Corrected plan')
        w.close()


def test_changes_view_restores_through_policy_and_refuses_owner_conflict(tmp_path):
    application=app();w=Window(Worker(Store(tmp_path/'state')))
    root=tmp_path/'project';root.mkdir();(root/'example.txt').write_text('before')
    try:
        project=w.worker.catalog.create_project('Example',root)
        c=w.worker.catalog.create_conversation('Tracked changes',project['id'])
        w.refresh_conversations(c['id']);w.switch_conversation()
        read=w.worker.router.call('file.read',{'conversation_id':c['id'],'path':'example.txt'})
        assert read['ok'] and 'sha256' not in read['payload']
        written=w.worker.router.call('file.edit',{'conversation_id':c['id'],'path':'example.txt','old':'before','new':'after'})
        assert written['ok']
        w.tabs.setCurrentIndex(3)
        assert w.changes_tree.topLevelItemCount()==1 and '+after' in w.change_diff.toPlainText()
        w.profile.setCurrentIndex(w.profile.findData('read_only'))
        w.refresh_activity();assert not w.restore_button.isEnabled()
        w.profile.setCurrentIndex(w.profile.findData('project'));w.refresh_activity()
        (root/'example.txt').write_text('owner edit')
        w.restore_button.click()
        assert (root/'example.txt').read_text()=='owner edit'
        assert 'conflict' in w.change_notice.text()
        (root/'example.txt').write_text('after')
        w.restore_button.click()
        assert (root/'example.txt').read_text()=='before'
        assert not w.restore_button.isEnabled()
    finally:w.close()


def test_run_review_attributes_outputs_and_rechecks_new_revision(tmp_path):
    app()
    from PySide6.QtWidgets import QPushButton
    w=Window(Worker(Store(tmp_path/'state')))
    router=w.worker.router
    catalog=w.worker.catalog

    def fixture(label):
        root=tmp_path/label
        root.mkdir()
        project=catalog.create_project(label,root)
        return catalog.create_conversation(label,project['id'])['id']

    def call(cid,rid,tool,**values):
        result=router.call(tool,{'conversation_id':cid,'run_id':rid,**values})
        assert result['ok'],result
        return result['payload']

    def review(title):
        w.tabs.setCurrentIndex(8)
        row=w.overview_tree.findItems(title,Qt.MatchFlag.MatchExactly)[0]
        w.overview_tree.setCurrentItem(row)
        next(b for b in w.pages.widget(8).findChildren(QPushButton)
             if b.text()=='Open run review').click()

    try:
        a,b=fixture('Alpha'),fixture('Beta')
        run_a=router.execution.begin_run(a)
        run_b=router.execution.begin_run(b)
        router.execution.state(a,run_a,'acknowledged')
        router.execution.state(b,run_b,'acknowledged')
        call(a,run_a,'file.write',path='alpha.txt',text='work in alpha\n')
        call(b,run_b,'file.write',path='beta.txt',text='work in beta\n')
        assert call(a,run_a,'shell.run',shell='cmd',command='echo Failed alpha & exit /b 7')['exit_code']==7
        assert call(b,run_b,'shell.run',shell='cmd',command='echo Checked beta')['exit_code']==0
        review('Alpha')
        assert w.current_id==a and w.tabs.currentIndex()==3
        assert 'work in alpha' in w.change_diff.toPlainText()
        assert 'Failed alpha' in w.review_output.toPlainText()
        assert w.review_jobs.topLevelItem(0).text(2)=='7'
        assert 'Checks needed for' in w.review_summary.text()

        review('Beta')
        assert 'work in beta' in w.change_diff.toPlainText()
        assert 'Failed alpha' not in w.review_output.toPlainText()
        assert 'Checked beta' in w.review_output.toPlainText()
        assert 'Checks cover 1' in w.review_summary.text()
        call(b,run_b,'file.write',path='next.txt',text='new work\n')
        w.refresh_activity()
        assert 'Checks needed for 1 of 2 request changes' in w.review_summary.text()
        router.execution.state(b,run_b,'remote_finished')
        follow=router.execution.begin_run(b)
        router.execution.state(b,follow,'interrupted')
        w.refresh_activity()
        assert 'Interrupted' in w.review_summary.text()
        assert w.review_jobs.topLevelItemCount()==0
        w.review_run.setCurrentIndex(w.review_run.findData(run_b))
        assert 'Turn ended' in w.review_summary.text()
        assert 'Checked beta' in w.review_output.toPlainText()
    finally:
        w.close()


def test_plan_preview_and_astral_diff_highlighting(tmp_path):
    application=app()
    w=Window(Worker(Store(tmp_path)))
    try:
        source='- [x] Review the change\n- [ ] Run the checks'
        w.worker.catalog.plan(w.current_id,source)
        w.load_plan()
        w.plan_tabs.setCurrentIndex(0)
        assert 'Review the change' in w.plan_preview.toPlainText()
        assert 'Run the checks' in w.plan_preview.toPlainText()
        assert w.plan_editor.toPlainText()==source
        w.resize(850,600);w.show();application.processEvents()
        w.input.setPlainText('My draft')
        for index in (2,3,6):
            w.tabs.setCurrentIndex(index);application.processEvents()
            assert w.composer_area.isHidden()
        w.tabs.setCurrentIndex(2);application.processEvents()
        assert w.plan_preview.height()>100
        w.tabs.setCurrentIndex(0);application.processEvents()
        assert w.composer_area.isVisible() and w.input.toPlainText()=='My draft'

        w.change_diff.setPlainText('--- a/sample.txt\n@@ -1 +1 @@\n-old\n+New melody 🎵')
        w.diff_highlighter.rehighlight()
        document=w.change_diff.document()
        assert document.findBlockByNumber(0).layout().formats()[0].format.foreground().color().name()=='#566072'
        added=document.lastBlock().layout().formats()[0]
        assert added.format.foreground().color().name()=='#216344'
        assert added.length==len(document.lastBlock().text().encode('utf-16-le'))//2
    finally:
        w.close()
