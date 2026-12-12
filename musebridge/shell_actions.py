"""Navigation and presentation behavior, kept separate from the Muse runtime."""
import asyncio
import html
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from PySide6.QtCore import Qt,QUrl,QTimer,QPoint,QBuffer,QIODevice
from PySide6.QtGui import QBrush,QColor,QDesktopServices,QTextCursor,QPixmap
from PySide6.QtWidgets import (QApplication,QTreeWidgetItem,QMenu,QInputDialog,QFileDialog,
    QDialog,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QPlainTextEdit,QTreeWidget,QSplitter)
from .presentation import icon,markdown_fragment


class ShellActions:
    def enqueue_message(self):
        try:
            if self.worker.router.artifacts.drafts(self.current_id):raise ValueError('Send attached documents directly before queueing another request')
            c=self.worker.catalog.conversation(self.current_id)
            if c['title']=='New conversation' and self.input.toPlainText().strip():
                self.worker.catalog.rename_conversation(self.current_id,self.input.toPlainText().strip().splitlines()[0][:70]);self.refresh_conversations();self.load_header()
            self.worker.queue.add(self.current_id,self.input.toPlainText(),self.pending_image)
            self.input.clear();self.remove_attachment();self.save_draft()
            detail = ('Delivery is held.' if self.current_id not in self.worker.queue.enabled
                      else 'Delivery waits for the current turn to settle.')
            self.handle_activity('Follow-up queued. '+detail)
        except ValueError as exc:self.handle_activity(str(exc))

    def load_attachment(self):
        self.pending_image=self.worker.attachments.draft(self.current_id)
        documents=self.worker.router.artifacts.drafts(self.current_id)
        self.attachment_row.setVisible(self.pending_image is not None or bool(documents))
        labels=([self.pending_image.filename] if self.pending_image else [])+[d['filename'] for d in documents]
        self.attachment_label.setText(' · '.join(labels));self.attachment_label.setToolTip('Preview image or view attached documents')
        if hasattr(self,'queue_draft'):
            self._draft_has_documents=bool(documents)
            self.update_queue_draft()

    def update_queue_draft(self):
        self.queue_draft.setEnabled(
            not getattr(self,'_draft_has_documents',False)
            and bool(self.input.toPlainText().strip() or self.pending_image is not None)
        )

    def set_attachment(self,image):
        self.worker.attachments.draft(self.current_id,image)
        self.load_attachment();self.handle_activity('Image attached. It will be sent when you send this message.')

    def attach_image(self):
        filename,_=QFileDialog.getOpenFileName(self,'Attach image','','Images (*.png *.jpg *.jpeg *.gif *.webp)')
        if filename:
            from .media import load_image
            try:self.set_attachment(load_image(filename))
            except ValueError as exc:self.handle_activity(str(exc))

    def paste_image(self,image):
        from .media import from_bytes
        try:
            buffer=QBuffer();buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            if not image.save(buffer,'PNG'):raise ValueError('Clipboard image could not be encoded')
            self.set_attachment(from_bytes(bytes(buffer.data()),'image/png','clipboard.png'))
        except (ValueError,AttributeError) as exc:self.handle_activity(str(exc))

    def remove_attachment(self):
        self.worker.attachments.draft(self.current_id,clear=True);self.worker.router.artifacts.clear_drafts(self.current_id);self.load_attachment()

    def preview_attachment(self):
        if not self.pending_image:self.tabs.setCurrentIndex(7);return
        self.preview_image(self.pending_image)

    def preview_image(self,image):
        dialog=QDialog(self);dialog.setWindowTitle(image.filename);layout=QVBoxLayout(dialog)
        pixmap=QPixmap();pixmap.loadFromData(image.data)
        label=QLabel();label.setPixmap(pixmap.scaled(850,650,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation));layout.addWidget(label)
        dialog.exec()

    def refresh_navigation(self):
        self.navigation.blockSignals(True);self.navigation.clear();self.nav_items={};self.active_nav_items={}
        self.active_group=QTreeWidgetItem(['Active & Live · 0/3'])
        self.active_group.setIcon(0,icon('activity','#544c8b'))
        self.active_group.setFirstColumnSpanned(True)
        self.active_group.setFlags(self.active_group.flags() & ~Qt.ItemFlag.ItemIsSelectable)
        self.navigation.addTopLevelItem(self.active_group)
        main_item=QTreeWidgetItem(['Main · Atlas'])
        main_item.setIcon(0,icon('chat','#514797'))
        main_item.setData(0,Qt.ItemDataRole.UserRole,'main')
        main_item.setToolTip(0,'Main Atlas conversation (shared with mobile/web app)')
        self.active_group.addChild(main_item)
        self.active_nav_items['main']=main_item
        self.active_group.setExpanded(True)
        from .remote_sync import remote_sources
        remotes=remote_sources(self.worker.catalog)
        conversations=defaultdict(list)
        for chat in self.worker.catalog.conversations():
            if chat['id']!='main':
                conversations[chat['project_id']].append(chat)
        projects=self.worker.catalog.projects()+[{'id':None,'name':'Conversations','root':''}]
        for project in projects:
            pid=project['id']
            rows=conversations[pid]
            if not rows and pid is None:continue
            parent=QTreeWidgetItem([project['name']]);parent.setIcon(0,icon('folder','#62578d'))
            parent.setFirstColumnSpanned(True)
            parent.setData(0,Qt.ItemDataRole.UserRole+1,pid)
            parent.setFlags(parent.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            self.navigation.addTopLevelItem(parent)
            if pid:
                parent.setToolTip(0,project['root'])
            for c in rows:
                label=c['title']
                item=QTreeWidgetItem([label]);item.setData(0,Qt.ItemDataRole.UserRole,c['id'])
                if c['id'] in remotes:
                    item.setIcon(0,icon('chat','#4d9a79'))
                    item.setText(1,'Remote')
                item.setToolTip(0,c['title']);parent.addChild(item);self.nav_items[c['id']]=item
            parent.setExpanded(True)
        if self.current_id in self.nav_items:self.navigation.setCurrentItem(self.nav_items[self.current_id])
        self.navigation.blockSignals(False);self.refresh_work_indicators();self.filter_navigation()

    def navigation_selected(self,item,previous=None):
        if item is None:return
        cid=item.data(0,Qt.ItemDataRole.UserRole)
        if cid=='main':
            if hasattr(self,'companion'):self.companion.open_chat()
            if self.current_id in self.nav_items:
                self.navigation.blockSignals(True)
                self.navigation.setCurrentItem(self.nav_items[self.current_id])
                self.navigation.blockSignals(False)
            return
        if cid:
            index=self.conversations.findData(cid)
            if index>=0:self.conversations.setCurrentIndex(index)

    def link_remote_chat_dialog(self):
        from PySide6.QtWidgets import QFormLayout,QLineEdit,QComboBox,QDialogButtonBox
        from .remote_sync import side_chat_sync_prompt
        dialog=QDialog(self);dialog.setWindowTitle('Link Android / Muse side-chat');dialog.resize(520,270)
        layout=QVBoxLayout(dialog)
        hint=QLabel('Paste a side-chat session_id from your Muse Agent app, or sync chats published by Atlas on its VM.')
        hint.setWordWrap(True);layout.addWidget(hint)
        form=QFormLayout()
        session_edit=QLineEdit();session_edit.setPlaceholderText('e.g. 6f1c2d4e-0b7a-4c3e-9f5d-2a8b1e0c7d93')
        form.addRow('Session ID',session_edit)
        title_edit=QLineEdit();title_edit.setPlaceholderText('Optional display title')
        form.addRow('Title',title_edit)
        project_combo=QComboBox();project_combo.addItem('No workspace (chat only)',None)
        for proj in self.worker.catalog.projects():
            project_combo.addItem(f"{proj['name']} — {proj['root']}",proj['id'])
        form.addRow('Workspace',project_combo)
        layout.addLayout(form)
        actions=QHBoxLayout()
        sync_btn=QPushButton('Sync from VM');sync_btn.clicked.connect(lambda:(self.worker.sync_remote_chats(),dialog.accept()))
        actions.addWidget(sync_btn)
        ask_btn=QPushButton('Ask Atlas in Main')
        def ask_atlas():
            if hasattr(self,'companion'):
                self.companion.panel.input.setPlainText(side_chat_sync_prompt())
                self.companion.open_chat()
            else:
                QApplication.clipboard().setText(side_chat_sync_prompt())
                self.handle_activity('Copied side-chat sync prompt to clipboard.')
            dialog.accept()
        ask_btn.clicked.connect(ask_atlas);actions.addWidget(ask_btn)
        actions.addStretch();layout.addLayout(actions)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept);buttons.rejected.connect(dialog.reject);layout.addWidget(buttons)
        if dialog.exec() and session_edit.text().strip():
            try:
                attached=self.worker.link_remote_chat(session_edit.text().strip(),title_edit.text().strip() or None,project_combo.currentData())
                self.refresh_conversations(attached['id']);self.switch_conversation()
            except ValueError as exc:
                self.handle_activity(str(exc))

    def filter_navigation(self,*unused):
        query=self.search.text().strip().casefold()
        for i in range(self.navigation.topLevelItemCount()):
            parent=self.navigation.topLevelItem(i)
            if not parent.childCount():
                parent.setHidden(bool(query and query not in parent.text(0).casefold()));continue
            group_match=query in parent.text(0).casefold()
            matches=False
            for j in range(parent.childCount()):
                child=parent.child(j);match=not query or group_match or query in child.text(0).casefold()
                child.setHidden(not match);matches|=match
            parent.setHidden(not matches and bool(query));parent.setExpanded(True)

    def navigation_menu(self,position):
        item=self.navigation.itemAt(position)
        if not item:return
        cid=item.data(0,Qt.ItemDataRole.UserRole)
        if cid:
            self.navigation_selected(item)
            self.conversation_menu(self.navigation.viewport().mapToGlobal(position))

    def toggle_sidebar(self):
        self.sidebar.setVisible(not self.sidebar.isVisible())
        self.worker.catalog.preference('sidebar_hidden',self.sidebar.isHidden())

    def refresh_compact_layout(self,*unused):
        if hasattr(self,'composer_area'):
            self.composer_area.setVisible(self.height()>=720 or self.tabs.currentIndex()==0)

    def connection_menu(self):
        menu=QMenu(self)
        menu.addAction('Connect',self.worker.connect)
        menu.addAction('Disconnect',self.worker.disconnect)
        menu.addSeparator();menu.addAction('Pair this PC…',self.pair_dialog)
        menu.exec(self.status_pill.mapToGlobal(self.status_pill.rect().topRight()))

    def conversation_menu(self,position=None):
        menu=QMenu(self)
        menu.addAction('New conversation',self.new_conversation)
        from .project_ui import continue_new_chat,notes_dialog,git_dialog,hooks_dialog,mcp_dialog,vision_dialog
        menu.addAction('Continue in new chat…',lambda:continue_new_chat(self))
        menu.addAction('Project continuity…',lambda:notes_dialog(self))
        menu.addAction('Git review / worktrees…',lambda:git_dialog(self))
        menu.addAction('Local lifecycle hooks…',lambda:hooks_dialog(self))
        from .edit_check_settings import show_edit_check_settings
        menu.addAction('Checks after file edits…',lambda:show_edit_check_settings(self))
        from .finish_check_settings import show_finish_check_settings
        menu.addAction('Finish-line verification…',lambda:show_finish_check_settings(self))
        menu.addAction('Automatic visual feedback…',lambda:vision_dialog(self))
        menu.addAction('Local MCP integrations…',lambda:mcp_dialog(self))
        menu.addAction('Queue current message',self.enqueue_message)
        menu.addAction('Artifacts / attach document…',lambda:self.tabs.setCurrentIndex(7))
        menu.addAction('Work across conversations',lambda:self.tabs.setCurrentIndex(8))
        rename=menu.addAction('Rename…',self.rename_conversation);rename.setEnabled(self.current_id!='main')
        menu.addAction('Export conversation…',self.export_conversation)
        menu.addAction('Copy latest reply',self.copy_latest_reply)
        menu.addSeparator();menu.addAction('Project instructions…',self.instructions_dialog)
        menu.addAction('Plan & goal',lambda:self.tabs.setCurrentIndex(2))
        menu.addAction('Jobs',self.jobs_dialog)
        menu.addSeparator();menu.addAction('Continue goal',self.continue_goal)
        menu.addAction('Stop work',self.worker.stop_work);menu.addAction('Resume work',self.worker.resume_work)
        menu.addSeparator();menu.addAction('End voice',self.worker.end_voice)
        mute=menu.addAction('Mute microphone');mute.setCheckable(True)
        mute.setChecked(bool(self.worker.voice and self.worker.voice.audio and self.worker.voice.audio.muted))
        mute.toggled.connect(self.worker.mute_voice)
        menu.addAction('Interrupt spoken reply',self.worker.interrupt_voice)
        menu.addSeparator();archive=menu.addAction('Archive locally',self.archive_conversation);archive.setEnabled(self.current_id!='main')
        archive.setToolTip('Hide this conversation locally. Its data and Muse chat remain available.')
        menu.exec(position if isinstance(position,QPoint) else self.send.mapToGlobal(self.send.rect().topLeft()))

    def rename_conversation(self):
        c=self.worker.catalog.conversation(self.current_id)
        if self.current_id=='main':return
        title,ok=QInputDialog.getText(self,'Rename conversation','Title:',text=c['title'])
        if ok and title.strip():
            try:self.worker.catalog.rename_conversation(self.current_id,title)
            except ValueError as exc:self.handle_activity(str(exc));return
            self.refresh_conversations();self.load_header()

    def archive_conversation(self):
        if self.current_id=='main':return
        if not self.save_draft() or (self.plan_dirty and not self.save_plan(quiet=True)):return
        self.worker.catalog.archive_conversation(self.current_id)
        self.worker.queue.hold(self.current_id)
        self.worker.router.vision.hold(self.current_id)
        self.refresh_conversations(self.side_conversation());self.switch_conversation()
        self.handle_activity('Conversation archived locally. Restore it from View → Archived conversations.')

    def restore_conversation(self):
        rows=[c for c in self.worker.catalog.conversations(True) if c['archived']]
        if not rows:self.handle_activity('No archived conversations');return
        labels=[c['title']+' · '+c['id'][:8] for c in rows]
        title,ok=QInputDialog.getItem(self,'Restore conversation','Archived conversation:',labels,0,False)
        if ok:
            c=rows[labels.index(title)];self.worker.catalog.archive_conversation(c['id'],False)
            self.refresh_conversations(c['id']);self.switch_conversation()

    def export_conversation(self):
        c=self.worker.catalog.conversation(self.current_id)
        filename,_=QFileDialog.getSaveFileName(self,'Export conversation','conversation.md','Markdown (*.md)')
        if not filename:return
        text='# '+c['title']+'\n\n'+'\n\n'.join('## '+role+'\n\n'+body for role,body in self.rows.values())
        try:Path(filename).write_text(text,encoding='utf-8');self.handle_activity('Conversation exported')
        except OSError as exc:self.handle_activity('Export failed: '+str(exc))

    def copy_latest_reply(self):
        for role,text in reversed(list(self.rows.values())):
            if role=='Muse':QApplication.clipboard().setText(text);self.handle_activity('Reply copied');return
        self.handle_activity('No Muse reply to copy yet')

    def find_in_chat(self):
        query,ok=QInputDialog.getText(self,'Find in conversation','Find:')
        if ok and query:
            self.tabs.setCurrentIndex(0)
            if not self.chat.find(query):
                self.chat.moveCursor(QTextCursor.MoveOperation.Start)
                if not self.chat.find(query):self.handle_activity('No matching text in this conversation')

    def open_chat_link(self,url):
        if url.scheme() in ('https','http'):QDesktopServices.openUrl(url)
        elif url.scheme()=='muse-image':
            image=self.worker.attachments.message(self.current_id,url.path())
            if image:self.preview_image(image)
        elif url.scheme()=='muse-copy':
            blocks=getattr(self,'_code_blocks',[])
            try:idx=int(url.path())
            except ValueError:return
            if 0<=idx<len(blocks):
                QApplication.clipboard().setText(blocks[idx])
                self.handle_activity('Code copied to clipboard')
        elif url.scheme()=='muse-tab':
            tab_map={'chat':0,'activity':1,'plan':2,'changes':3,'tasks':4,'queue':5,'terminal':6,'artifacts':7,'overview':8}
            idx=tab_map.get(url.path().strip('/').lower())
            if idx is not None and hasattr(self,'tabs'):
                self.tabs.setCurrentIndex(idx)

    def toggle_inspector(self):
        if not hasattr(self,'inspector'):return
        opening=self.inspector.isHidden()
        self.inspector.setVisible(opening)
        if hasattr(self,'inspector_action'):
            self.inspector_action.setChecked(opening)
        self.worker.catalog.preference('inspector_open',opening)
        if opening:
            sizes=self.splitter.sizes()
            if len(sizes)==3 and sizes[2]<220:
                middle=max(420,sizes[1]-300)
                self.splitter.setSizes([sizes[0],middle,300])
            self.refresh_inspector()

    def refresh_inspector(self):
        if not hasattr(self,'inspector') or self.inspector.isHidden():return
        from .remote_mode import get_remote_mode
        rc=get_remote_mode(self.worker.catalog)
        live_count=len(self.worker.live_chat_ids()) if hasattr(self.worker,'live_chat_ids') else 0
        remote_label=f"ON ({rc['profile']})" if rc['enabled'] else 'Off'
        self.inspector_session_info.setText(f"Live slots: {live_count}/3 · Remote Mode: {remote_label}")
        runs=self.worker.catalog.rows('SELECT id,state,origin,created FROM runs WHERE conversation_id=? ORDER BY created DESC LIMIT 1',(self.current_id,))
        if not runs:
            self.inspector_run_summary.setText('No runs recorded for this conversation yet.')
            self.inspector_tools.clear();self.inspector_files.clear()
            return
        run=runs[0]
        snap=(self.current_id,run['id'],run['state'],
              self.worker.catalog.rows('SELECT count(*) AS n FROM tool_calls WHERE run_id=?',(run['id'],))[0]['n'])
        if snap==getattr(self,'_inspector_snapshot',None):return
        self._inspector_snapshot=snap
        self.inspector_run_summary.setText(f"Run {run['id'][:8]} · {run['origin']} · {run['state']}")
        self.inspector_tools.clear()
        calls=self.worker.catalog.rows('SELECT tool,state,created,finished FROM tool_calls WHERE run_id=? ORDER BY created DESC LIMIT 20',(run['id'],))
        for call in calls:
            dur='—'
            if call['finished'] is not None and call['created'] is not None:
                dur=f"{max(0.0,float(call['finished'])-float(call['created'])):.1f}s"
            self.inspector_tools.addTopLevelItem(QTreeWidgetItem([call['tool'],call['state'],dur]))
        self.inspector_files.clear()
        try:
            from .run_review import review_files
            for f in review_files(self.worker.router,self.current_id,run['id']):
                self.inspector_files.addTopLevelItem(QTreeWidgetItem([f['path'],f['kind']]))
        except Exception:
            pass

    def open_command_palette(self):
        from .command_palette import CommandPalette
        CommandPalette(self).exec()

    def show_slash_help(self):
        from .command_palette import SLASH_COMMANDS
        summary=' · '.join(cmd for cmd,_desc,_h in SLASH_COMMANDS)
        self.handle_activity('Slash commands: '+summary)

    def open_workspace(self):
        menu=self.workspace_menu()
        menu.exec(self.scope_button.mapToGlobal(self.scope_button.rect().bottomLeft()))

    def workspace_menu(self):
        """Build the same-chat workspace chooser for the scope control."""
        menu=QMenu(self)
        project=self.worker.catalog.context(self.current_id)['project']
        if project:
            menu.addAction('Open Folder',lambda:self.open_bound_workspace(project['root']))
            if hasattr(self,'tabs'):
                from .project_ui import git_dialog, isolated_worktree_dialog
                menu.addAction('Copy workspace path',lambda:QApplication.clipboard().setText(project['root']))
                menu.addAction('Open Terminal',lambda:self.tabs.setCurrentIndex(6))
                menu.addAction('Open run review',lambda:self.tabs.setCurrentIndex(3))
                menu.addAction('Git review…',lambda:git_dialog(self))
                create=menu.addAction('Create isolated worktree…',lambda:isolated_worktree_dialog(self))
                policy=self.worker.router.execution.policy(self.current_id)
                create.setEnabled(policy['profile']!='read_only' and not policy['paused'])
            menu.addSeparator()
        menu.addAction('Attach existing workspace…',self.attach_existing_workspace)
        menu.addAction('Create workspace from folder…',self.create_workspace_from_folder)
        return menu

    def open_bound_workspace(self,root):
        QDesktopServices.openUrl(QUrl.fromLocalFile(root))

    def attach_existing_workspace(self):
        projects=self.worker.catalog.projects()
        if not projects:
            self.handle_activity('No local workspaces are saved yet. Choose Create workspace from folder.');return
        labels=[f"{item['name']} — {item['root']}" for item in projects]
        selected,ok=QInputDialog.getItem(self,'Attach workspace to this chat','Workspace:',labels,0,False)
        if ok and selected in labels:
            self._bind_workspace(projects[labels.index(selected)]['id'])

    def create_workspace_from_folder(self):
        root=QFileDialog.getExistingDirectory(self,'Choose workspace folder')
        if not root:return
        path=Path(root).resolve()
        for project in self.worker.catalog.projects():
            if Path(project['root']).resolve()==path:
                self.handle_activity('This folder is already a saved workspace. Choose Attach existing workspace.');return
        name,ok=QInputDialog.getText(self,'Create workspace','Workspace name:',text=path.name)
        if not ok or not name.strip():return
        try:
            project=self.worker.catalog.create_project(name.strip(),path)
        except (ValueError,OSError) as exc:
            self.handle_activity('Workspace could not be created: '+str(exc));return
        self._bind_workspace(project['id'])

    def _bind_workspace(self,project_id):
        if not self.save_draft() or (self.plan_dirty and not self.save_plan(quiet=True)):return
        from .workspace_binding import bind_workspace
        try:
            result=bind_workspace(self.worker.router,self.current_id,project_id)
        except (ValueError,OSError,RuntimeError) as exc:
            self.handle_activity('Workspace was not attached: '+str(exc));return
        self.load_header();self.load_plan();self.refresh_navigation();self.refresh_activity()
        self.handle_activity('Workspace attached to this conversation.' if result['changed'] else 'This conversation already uses that workspace.')

    def toggle_voice(self):
        if self.worker.voice_active:self.worker.end_voice()
        else:self.worker.start_voice()

    def toggle_work(self):
        if self.worker.router.execution.paused:
            self.worker.resume_work()
        else:
            self.worker.stop_work()

    def refresh_remote_mode(self):
        if not hasattr(self, 'remote_button'):
            return
        from .remote_mode import get_remote_mode
        config = get_remote_mode(self.worker.catalog)
        labels = {'read_only': 'Read only', 'project': 'Project', 'desktop': 'Desktop'}
        if config['enabled']:
            self.remote_button.setText('Remote: ' + labels.get(config['profile'], config['profile']))
            self.remote_button.setProperty('remoteActive', True)
            target = self.worker.catalog.conversation(config['conversation_id'])['title']
            self.remote_button.setToolTip(
                f"Remote Mode ON ({labels.get(config['profile'], config['profile'])}) · Target: {target}\n"
                "Atlas messages from your phone/web app can run PC tools."
            )
        else:
            self.remote_button.setText('Remote: Off')
            self.remote_button.setProperty('remoteActive', False)
            self.remote_button.setToolTip('Remote Mode OFF · Only requests sent inside MuseBridge run PC tools.')
        self.remote_button.style().unpolish(self.remote_button)
        self.remote_button.style().polish(self.remote_button)

    def apply_remote_mode(self, enabled, profile=None, conversation_id=None):
        try:
            config = self.worker.router.set_remote_mode(enabled=enabled, profile=profile, conversation_id=conversation_id)
        except ValueError as exc:
            self.handle_activity(str(exc))
            return
        self.refresh_remote_mode()
        if config['enabled']:
            self.handle_activity(f"Remote Mode enabled ({config['profile']}) for {self.worker.catalog.conversation(config['conversation_id'])['title']}.")
        else:
            self.handle_activity('Remote Mode disabled. External phone/web requests stay read-only.')

    def remote_mode_menu(self):
        from .remote_mode import get_remote_mode
        config = get_remote_mode(self.worker.catalog)
        menu = QMenu(self)
        off = menu.addAction('Off (local requests only)')
        off.setCheckable(True); off.setChecked(not config['enabled'])
        off.triggered.connect(lambda: self.apply_remote_mode(False))
        for label, profile in (('Remote · Read only', 'read_only'), ('Remote · Project work', 'project'), ('Remote · Desktop control', 'desktop')):
            action = menu.addAction(label)
            action.setCheckable(True); action.setChecked(config['enabled'] and config['profile'] == profile)
            action.triggered.connect(lambda checked=False, p=profile: self.apply_remote_mode(True, profile=p))
        menu.addSeparator()
        target_menu = menu.addMenu('Target conversation / workspace')
        for row in self.worker.catalog.conversations():
            ctx = self.worker.catalog.context(row['id'])
            project = ctx['project']
            label = row['title'] + (f" ({project['name']})" if project else ' (no workspace)')
            act = target_menu.addAction(label)
            act.setCheckable(True); act.setChecked(row['id'] == config['conversation_id'])
            act.triggered.connect(lambda checked=False, cid=row['id']: self.apply_remote_mode(config['enabled'], conversation_id=cid))
        specs = self.worker.router.connection_specs
        if config['enabled'] and config['profile'] == 'desktop' and specs is not None and 'desktop.act' not in specs:
            menu.addSeparator()
            menu.addAction('Reconnect now to enable Desktop tools', self.worker.reconnect)
        menu.exec(self.remote_button.mapToGlobal(self.remote_button.rect().bottomLeft()))

    def update_status(self,text):
        self.status.setText(text);self.status_pill.setToolTip(text)
        connected=text.startswith('Connected') or text.startswith('New conversation ready')
        waiting=any(word in text.lower() for word in ('connecting','pairing '))
        label='Connected' if connected else 'Connecting…' if waiting else 'Offline'
        color='#4d9a79' if connected else '#c19346' if waiting else '#9aa1ad'
        self.status_pill.setText('●  '+label);self.status_pill.setStyleSheet('text-align:left; color:'+color+'; font-size:12px;')
        if not connected and not waiting and text not in ('Disconnected','Offline'):
            self.handle_activity(text)

    def handle_activity(self,text):
        self.activity.setText(text)
        error=any(term in text.lower() for term in ('failed','unavailable','not confirmed','refused'))
        self.activity.setStyleSheet('color:'+('#b35d58' if error else '#7e8795')+';')
        if text.startswith('Voice active'):
            self.voice_button.setIcon(icon('mic','#5179e8'));self.voice_button.setToolTip('End voice call')
        elif text.startswith('Voice ended') or text.startswith('Voice unavailable'):
            self.voice_button.setIcon(icon('mic'));self.voice_button.setToolTip('Start voice call')
        self.refresh_activity()

    def load_header(self):
        c=self.worker.catalog.conversation(self.current_id);context=self.worker.catalog.context(self.current_id)
        project=context['project'];self.title_label.setText(c['title']);self.title_label.setToolTip(c['title'])
        policy=self.worker.router.execution.policy(self.current_id)
        self.profile.blockSignals(True);self.profile.setCurrentIndex(self.profile.findData(policy['profile']));self.profile.blockSignals(False)
        self.project_label.setText(project['name'] if project else 'Your Muse · main conversation' if self.current_id=='main' else 'Your Muse · separate conversation')
        self.project_label.setToolTip(project['root'] if project else '')
        self.scope_button.setText(project['name'] if project else 'Conversation only')
        self.scope_button.setToolTip(project['root'] if project else 'Choose a workspace to enable file and command tools')
        self.empty_hint.setText('Describe a task in '+project['name']+'. Muse can work with its files and tools.' if project else 'Start a conversation, or choose a workspace to work on a project.')
        self.goal_button.setEnabled(bool(context['goal']));self.goal_button.setToolTip('Continue saved goal' if context['goal'] else 'Set a goal in the Plan tab first')

    def change_profile(self,*unused):
        self.worker.router.set_profile(self.current_id,self.profile.currentData())
        self.handle_activity('Execution profile: '+self.profile.currentText()+'. Applies to conversations in this project.')

    def capabilities_dialog(self):
        from .capabilities import manifest
        dialog=QDialog(self);dialog.setWindowTitle('Windows harness capabilities');dialog.resize(820,650)
        layout=QVBoxLayout(dialog)
        label=QLabel('Muse uses its existing VM skills with these Windows tools.');label.setWordWrap(True);layout.addWidget(label)
        view=QPlainTextEdit();view.setReadOnly(True);view.setPlainText(json.dumps(manifest(self.worker.router,self.current_id),indent=2,ensure_ascii=False));layout.addWidget(view,1)
        close=QPushButton('Close');close.clicked.connect(dialog.accept);layout.addWidget(close)
        dialog.exec()

    def load_plan(self):
        context=self.worker.catalog.context(self.current_id)
        for widget in (self.goal_editor,self.goal_state,self.plan_editor):widget.blockSignals(True)
        self.goal_editor.setText(context['goal']);self.goal_state.setCurrentText(context['goal_state']);self.plan_editor.setPlainText(context['plan'])
        for widget in (self.goal_editor,self.goal_state,self.plan_editor):widget.blockSignals(False)
        self.plan_dirty=False;self.plan_snapshot=(context['goal'],context['goal_state'],context['plan'])
        if getattr(self, '_plan_preview_conversation', None) != self.current_id:
            self._plan_preview_conversation = self.current_id
            self.plan_tabs.setCurrentIndex(0 if context['plan'].strip() else 1)
        self.render_plan_preview()

    def render_plan_preview(self,*unused):
        if self.plan_tabs.currentIndex()==0:
            source = self.plan_editor.toPlainText()
            self.plan_preview.setHtml(markdown_fragment(source) if source.strip()
                                      else '<p>Use Edit plan to add steps.</p>')

    def mark_plan_dirty(self,*unused):
        self.plan_dirty=True

    def save_plan(self,quiet=False):
        try:
            self.worker.catalog.plan(self.current_id,self.plan_editor.toPlainText(),self.goal_editor.text(),self.goal_state.currentText())
            self.plan_dirty=False;self.load_header()
            self.render_plan_preview()
            if not quiet:self.handle_activity('Plan saved')
            return True
        except ValueError as exc:
            self.handle_activity(str(exc));return False

    def save_and_continue_goal(self):
        if self.save_plan():self.continue_goal()

    def refresh_activity(self):
        if not hasattr(self,'pages'):return
        self.refresh_work_indicators()
        from .overview_ui import refresh_attention
        refresh_attention(self)
        if hasattr(self,'inspector') and not self.inspector.isHidden():
            self.refresh_inspector()
        if self.tabs.currentIndex()==0:
            latest_call=self.worker.catalog.rows(
                'SELECT count(*) AS n,max(finished) AS f,max(created) AS c FROM tool_calls WHERE conversation_id=?',
                (self.current_id,))[0]
            chat_snap=(self.current_id,latest_call['n'],latest_call['f'],latest_call['c'])
            if chat_snap!=getattr(self,'_chat_activity_snapshot',None):
                self._chat_activity_snapshot=chat_snap
                if latest_call['n']:
                    self.render_messages()
            return
        if self.tabs.currentIndex()==7:
            from .artifacts_ui import refresh_artifacts
            refresh_artifacts(self);return
        if self.tabs.currentIndex()==8:
            from .overview_ui import refresh_overview
            refresh_overview(self);return
        if self.tabs.currentIndex()==3:
            from .changes_ui import refresh_changes
            refresh_changes(self);return
        if self.tabs.currentIndex()==4:
            from .tasks_ui import refresh_tasks
            refresh_tasks(self);return
        if self.tabs.currentIndex()==5:
            from .queue_ui import refresh_queue
            refresh_queue(self);return
        if self.tabs.currentIndex()==6:
            from .terminal_ui import refresh_terminal
            refresh_terminal(self);return
        if self.tabs.currentIndex()==2:
            context=self.worker.catalog.context(self.current_id)
            snapshot=(context['goal'],context['goal_state'],context['plan'])
            if not self.plan_dirty and snapshot!=self.plan_snapshot:self.load_plan();self.load_header()
            return
        latest=self.worker.catalog.rows('SELECT max(seq) AS seq FROM events WHERE conversation_id=?',(self.current_id,))[0]['seq']
        snapshot=(self.current_id,latest)
        if snapshot==getattr(self,'_activity_snapshot',None):
            return
        events=self.worker.catalog.rows('SELECT * FROM events WHERE conversation_id=? ORDER BY seq DESC LIMIT 100',(self.current_id,))
        self._activity_snapshot=(self.current_id,events[0]['seq'] if events else None)
        self.activity_tree.clear()
        for event in events:
            data=json.loads(event['data']);kind=event['kind'];title=data.get('tool',kind.replace('.',' '))
            result=data.get('state') or (('Completed' if data.get('ok') else 'Failed') if kind=='tool.result' else data.get('reason') or data.get('profile') or kind.split('.')[-1])
            item=QTreeWidgetItem([datetime.fromtimestamp(event['created']).strftime('%H:%M:%S'),title,str(result)])
            item.setToolTip(0,json.dumps(data,indent=2));self.activity_tree.addTopLevelItem(item)
        self.activity_tree.setColumnWidth(0,95);self.activity_tree.setColumnWidth(1,250)

    def refresh_work_indicators(self):
        rows=self.worker.catalog.rows("""
            SELECT conversation_id,state,count(*) AS total FROM runs
            WHERE state IN ('sending','acknowledged') GROUP BY conversation_id,state
            UNION ALL
            SELECT conversation_id,state,count(*) AS total FROM request_queue_v1
            WHERE state IN ('pending','unknown') GROUP BY conversation_id,state
        """)
        states=defaultdict(dict)
        for row in rows:
            states[row['conversation_id']][row['state']]=row['total']

        def status(state):
            if state.get('unknown'):
                return 'Check queue','#994b22'
            if state.get('acknowledged'):
                return 'Working','#514797'
            if state.get('sending'):
                return 'Sending','#514797'
            if state.get('pending'):
                return f"{state['pending']} queued",'#586174'
            return '','#586174'

        from .remote_sync import remote_sources
        remotes=remote_sources(self.worker.catalog)
        live_ids=set(self.worker.live_chat_ids()) if hasattr(self.worker,'live_chat_ids') else set()
        voice_cid=getattr(self.worker.voice,'conversation_id',None) if self.worker.voice_active else None

        for cid,item in self.nav_items.items():
            label,color=status(states.get(cid,{}))
            if cid==voice_cid:
                label,color='Voice','#5179e8'
            elif not label and cid in live_ids:
                label,color='Live','#4d9a79'
            elif not label and cid in remotes:
                label,color='Remote','#586174'
            if item.text(1)!=label:
                item.setText(1,label)
                item.setForeground(1,QBrush(QColor(color)))
                item.setToolTip(1,'Inspect delivery in Queue' if label=='Check queue' else label)

        if hasattr(self,'active_group') and hasattr(self,'active_nav_items'):
            slot_count=len(live_ids)
            header=f'Active & Live · {slot_count}/3'
            if self.active_group.text(0)!=header:
                self.active_group.setText(0,header)
            main_item=self.active_nav_items.get('main')
            if main_item is not None:
                m_label,m_color=status(states.get('main',{}))
                if not m_label:
                    m_label,m_color=('Connected','#4d9a79') if self.status_pill.text().endswith('Connected') else ('Main','#7a818f')
                if main_item.text(1)!=m_label:
                    main_item.setText(1,m_label)
                    main_item.setForeground(1,QBrush(QColor(m_color)))
            desired=[]
            for cid,item in self.nav_items.items():
                st=states.get(cid,{})
                if st or cid in live_ids or cid in remotes or cid==voice_cid:
                    desired.append((cid,item.text(0),item.text(1),item.foreground(1)))
            existing_cids=[c for c in self.active_nav_items if c!='main']
            if [c for c,_,_,_ in desired]!=existing_cids:
                self.navigation.blockSignals(True)
                for cid in existing_cids:
                    child=self.active_nav_items.pop(cid)
                    self.active_group.removeChild(child)
                for cid,title,lbl,brush in desired:
                    mirror=QTreeWidgetItem([title,lbl])
                    mirror.setData(0,Qt.ItemDataRole.UserRole,cid)
                    mirror.setForeground(1,brush)
                    mirror.setIcon(0,icon('chat','#4d9a79' if cid in remotes else '#514797'))
                    self.active_group.addChild(mirror)
                    self.active_nav_items[cid]=mirror
                self.navigation.blockSignals(False)
                self.filter_navigation()
            else:
                for cid,title,lbl,brush in desired:
                    mirror=self.active_nav_items[cid]
                    if mirror.text(0)!=title:mirror.setText(0,title)
                    if mirror.text(1)!=lbl:mirror.setText(1,lbl);mirror.setForeground(1,brush)

        current=states.get(self.current_id,{})
        label,_=status(current)
        if label.endswith(' queued'):
            label=''
        paused=self.worker.router.execution.paused
        if paused:
            label='Work stopped'
        self.run_status.setText(label)
        self.run_status.setVisible(bool(label))
        self.stop_button.setText('Resume Work' if paused else 'Stop Work')
        self.stop_button.setToolTip('Resume local work. Resume held queues from Queue.'
            if paused else 'Stop local work and hold queues across conversations')
        self.refresh_remote_mode()
        pending=current.get('pending',0)
        queue_label=f'Queue ({pending})' if pending else 'Queue'
        if self.tabs.tabText(5)!=queue_label:
            self.tabs.setTabText(5,queue_label)

    def save_ui_state(self):
        self.worker.catalog.preference('last_conversation',self.current_id)
        self.worker.catalog.preference('window_geometry',bytes(self.saveGeometry()).hex())
        self.worker.catalog.preference('splitter_sizes',self.splitter.sizes())

    def open_jobs(self):
        cid=self.current_id
        dialog=QDialog(self);dialog.setWindowTitle('Conversation jobs');dialog.resize(850,590)
        layout=QVBoxLayout(dialog);layout.setContentsMargins(20,18,20,18);layout.setSpacing(12)
        title=QLabel('Jobs');title.setStyleSheet('font-size:20px;font-weight:600;');layout.addWidget(title)
        hint=QLabel('Command output and exit codes for this conversation.');hint.setObjectName('subtitle');layout.addWidget(hint)
        split=QSplitter(Qt.Orientation.Vertical);table=QTreeWidget();table.setHeaderLabels(['Job','State','Exit code'])
        table.setRootIsDecorated(False);table.setObjectName('activity');split.addWidget(table)
        output=QPlainTextEdit();output.setReadOnly(True);output.setPlaceholderText('Select a job to inspect its output.')
        output.setStyleSheet('font-family:Consolas;font-size:12px;border:1px solid #e5e8ee;border-radius:7px;padding:8px;')
        split.addWidget(output);split.setSizes([160,280]);layout.addWidget(split,1)
        row=QHBoxLayout();detail=QLabel('');detail.setObjectName('subtitle');row.addWidget(detail,1)
        copy=QPushButton('Copy output');copy.clicked.connect(lambda:QApplication.clipboard().setText(output.toPlainText()));row.addWidget(copy)
        cancel=QPushButton('Cancel job');row.addWidget(cancel);layout.addLayout(row)
        def show_output(*unused):
            item=table.currentItem()
            if not item:cancel.setEnabled(False);return
            job_id=item.data(0,Qt.ItemDataRole.UserRole)
            first=self.worker.router.jobs.status(job_id)
            pages=[first['output']];cursor=first['cursor']
            for _ in range(15):
                if cursor>=first.get('output_end',cursor):break
                page=self.worker.router.jobs.status(job_id,cursor)
                if page['cursor']<=cursor:break
                pages.append(page['output']);cursor=page['cursor']
            text=('Earlier output was truncated.\n\n' if first['truncated'] else '')+''.join(pages)
            if text!=output.toPlainText():
                bar=output.verticalScrollBar();bottom=bar.maximum()-bar.value()<30;position=bar.value()
                output.setPlainText(text);bar.setValue(bar.maximum() if bottom else min(position,bar.maximum()))
            detail.setText(first['error'] or first['state'].replace('_',' ').capitalize())
            cancel.setEnabled(first['state'] in ('accepted','running'))
        def refresh():
            current=table.currentItem();selected=current.data(0,Qt.ItemDataRole.UserRole) if current else None
            table.blockSignals(True);table.clear()
            links=self.worker.catalog.rows('SELECT job_id FROM job_links WHERE conversation_id=? ORDER BY rowid DESC LIMIT 100',(cid,))
            for entry in links:
                job=self.worker.router.jobs.status(entry['job_id'])
                item=QTreeWidgetItem([job['job_id'][:8],job['state'].replace('_',' ').capitalize(),str(job['exit_code']) if job['exit_code'] is not None else '—'])
                item.setToolTip(0,job['job_id']);item.setData(0,Qt.ItemDataRole.UserRole,job['job_id']);table.addTopLevelItem(item)
                if job['job_id']==selected:table.setCurrentItem(item)
            if not table.currentItem() and table.topLevelItemCount():table.setCurrentItem(table.topLevelItem(0))
            table.blockSignals(False);table.setColumnWidth(0,170);table.setColumnWidth(1,230);show_output()
            if not links:detail.setText('No jobs have run in this conversation yet.')
        def cancel_job():
            item=table.currentItem()
            if not item:return
            cancel.setEnabled(False);job_id=item.data(0,Qt.ItemDataRole.UserRole)
            asyncio.run_coroutine_threadsafe(asyncio.to_thread(self.worker.router.jobs.cancel,job_id),self.worker.loop)
            detail.setText('Cancellation requested…')
        cancel.clicked.connect(cancel_job);table.currentItemChanged.connect(show_output)
        timer=QTimer(dialog);timer.setInterval(1000);timer.timeout.connect(refresh);refresh();timer.start()
        dialog.exec();timer.stop()
