"""In-process QWebChannel bridge exposing MuseBridge state and actions to the modern UI."""
from __future__ import annotations

import base64
import json
from pathlib import Path
import shutil
import uuid

from PySide6.QtCore import QBuffer, QIODevice, QObject, QTimer, QUrl, Qt, Signal, Slot
from PySide6.QtGui import QDesktopServices, QImage
from PySide6.QtWidgets import QApplication, QFileDialog

from ..avatar_sync import avatar_publish_prompt, synced_asset_root
from ..command_palette import list_workspace_files
from ..companion_engine import get_companion_settings, set_companion_settings
from ..main_chat import connection_label
from ..overview_ui import work_rows
from ..remote_mode import get_remote_mode, set_remote_mode as persist_remote_mode
from ..remote_sync import is_remote_conversation, remote_sources, side_chat_sync_prompt
from ..run_review import RUN_STATES, review_jobs, review_runs
from ..shell_output import shape_output


def _ok(**payload) -> str:
    return json.dumps({'ok': True, **payload}, ensure_ascii=False)


def _err(message: str) -> str:
    return json.dumps({'ok': False, 'error': str(message)}, ensure_ascii=False)


class HarnessBridge(QObject):
    """QObject registered on QWebChannel as `bridge` for the modern UI."""

    stateChanged = Signal(str)
    toast = Signal(str)

    def __init__(self, window, worker):
        super().__init__(window)
        self.window = window
        self.worker = worker
        self.catalog = worker.catalog
        saved = self.catalog.preference('last_conversation', default='main')
        self.current_id = self._valid_cid(saved)
        self.worker.conversation_id = self.current_id
        self.ui_theme = 'light' if self.catalog.preference('ui_theme', default='dark') == 'light' else 'dark'
        self.connection_text = 'Offline'
        self.activity_text = ''
        self._avatar_cache: tuple[str, str] | None = None
        self._shadow_cache: dict[tuple[str, str, str], list[dict]] = {}
        self._msg_limit = 120
        self._last_snapshot_json = ''
        self._emit_timer = QTimer(self)
        self._emit_timer.setSingleShot(True)
        self._emit_timer.setInterval(80)
        self._emit_timer.timeout.connect(self._flush_state)
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(2500)
        self._poll_timer.timeout.connect(self._poll_state)
        self._poll_timer.start()

        worker.status.connect(self._on_status)
        worker.activity.connect(self._on_activity)
        worker.conversation_message.connect(self._on_message)
        worker.send_state.connect(lambda *_: self.schedule_emit())
        worker.manual_ack.connect(self._on_manual_ack)
        worker.send_error.connect(self._on_send_error)
        worker.avatar_synced.connect(self._on_avatar_synced)
        worker.remote_chats_synced.connect(self._on_remote_chats_synced)
        worker.sync_error.connect(lambda msg: self._push_toast(msg, 'error'))

    def _valid_cid(self, cid: str | None) -> str:
        if isinstance(cid, str) and cid:
            if cid == 'main':
                return 'main'
            try:
                if not self.catalog.conversation(cid)['archived']:
                    return cid
            except ValueError:
                pass
        return 'main'

    def _push_toast(self, text: str, kind: str = 'info') -> None:
        self.toast.emit(json.dumps({'text': text, 'kind': kind}, ensure_ascii=False))

    def schedule_emit(self) -> None:
        if not self._emit_timer.isActive():
            self._emit_timer.start()

    def _flush_state(self) -> None:
        payload = json.dumps(self.build_state(), ensure_ascii=False)
        if payload != self._last_snapshot_json:
            self._last_snapshot_json = payload
            self.stateChanged.emit(payload)

    def _poll_state(self) -> None:
        self._flush_state()

    def _on_status(self, text: str) -> None:
        self.connection_text = text
        self.schedule_emit()

    def _on_activity(self, text: str) -> None:
        self.activity_text = text
        self.schedule_emit()

    def _on_message(self, cid: str, *_unused) -> None:
        if cid == self.current_id:
            self.schedule_emit()

    def _on_manual_ack(self, cid: str, _text: str) -> None:
        if cid == self.current_id:
            self.schedule_emit()

    def _on_send_error(self, cid: str, msg: str) -> None:
        if cid == self.current_id:
            self._push_toast(msg, 'error')
            self.schedule_emit()

    def _on_avatar_synced(self, res: dict) -> None:
        self._avatar_cache = None
        if hasattr(self.window, 'companion'):
            self.window.companion.apply_appearance()
        self._push_toast(f"Atlas avatar synced ({len(res.get('files', []))} file(s)).", 'success')
        self.schedule_emit()

    def _on_remote_chats_synced(self, chats: list) -> None:
        self._push_toast(
            f'Synced {len(chats)} Android side-chat(s).' if chats else 'No Android side-chats found on VM.',
            'info',
        )
        self.schedule_emit()

    def avatar_data_url(self) -> str:
        """Return Atlas's current avatar image as a cached PNG data URL."""
        custom = self.catalog.preference('atlas_custom', default='')
        use_synced = bool(self.catalog.preference('atlas_use_synced', default=True))
        synced_root = synced_asset_root(self.worker.store.directory) if use_synced else None
        assets = Path(__file__).resolve().parents[1] / 'assets' / 'atlas'
        candidates: list[Path] = []
        if isinstance(custom, str) and custom and Path(custom).is_file():
            candidates.append(Path(custom))
        if synced_root is not None:
            candidates.extend([
                synced_root / 'atlas-cutout.png',
                synced_root / 'stills' / ('atlas-still-darkmode.webp' if self.ui_theme == 'dark' else 'atlas-still.webp'),
                synced_root / 'stills' / 'atlas-still.webp',
            ])
        candidates.extend([
            assets / 'atlas-cutout.png',
            assets / 'stills' / ('atlas-still-darkmode.webp' if self.ui_theme == 'dark' else 'atlas-still.webp'),
            assets / 'stills' / 'atlas-still.webp',
        ])
        chosen = next((p for p in candidates if p.is_file()), None)
        cache_key = f'{chosen}:{chosen.stat().st_mtime_ns if chosen else 0}:{self.ui_theme}'
        if self._avatar_cache and self._avatar_cache[0] == cache_key:
            return self._avatar_cache[1]
        if chosen is None:
            return ''
        image = QImage(str(chosen))
        if image.isNull():
            return ''
        scaled = image.scaled(128, 128, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        if not scaled.save(buf, 'PNG'):
            return ''
        url = 'data:image/png;base64,' + base64.b64encode(bytes(buf.data())).decode('ascii')
        self._avatar_cache = (cache_key, url)
        return url

    def _run_files(self, cid: str, run_id: str, run_state: str = '') -> list[dict]:
        settled = run_state not in ('', 'sending', 'acknowledged', 'local')
        cache_key = (cid, run_id, run_state)
        if settled and cache_key in self._shadow_cache:
            return self._shadow_cache[cache_key]
        router = self.worker.router
        direct = router.checkpoints.list(cid, run_id)['edits']
        shadow_edits = []
        try:
            shadow = router.shadow.review(cid, run_id, include_diff=False) or {}
            shadow_edits = shadow.get('edits', [])
        except (OSError, RuntimeError, ValueError):
            pass
        direct_paths = {item['path'] for item in direct}
        combined = [
            {**item, 'edit_id': f'shadow:{run_id}:{item["path"]}', 'state': 'finished'}
            for item in shadow_edits if item['path'] not in direct_paths
        ] + direct
        out = [
            {
                'path': f['path'],
                'kind': f.get('change_kind', 'modified'),
                'edit_id': f.get('edit_id', ''),
                'source': f.get('source', 'checkpoint'),
                'restored': bool(f.get('restored')),
                'run_id': f.get('run_id', run_id),
            }
            for f in combined
        ]
        if settled:
            if len(self._shadow_cache) >= 32:
                self._shadow_cache.pop(next(iter(self._shadow_cache)))
            self._shadow_cache[cache_key] = out
        return out

    def _run_summary(self, cid: str, run: dict) -> dict:
        run_id = run['id']
        calls = self.catalog.rows(
            'SELECT id,tool,state,created,finished,error_code FROM tool_calls WHERE run_id=? AND conversation_id=? ORDER BY created DESC LIMIT 16',
            (run_id, cid),
        )
        tool_calls = []
        for call in reversed(calls):
            dur = None
            if call['finished'] is not None and call['created'] is not None:
                dur = round(max(0.0, float(call['finished']) - float(call['created'])), 2)
            tool_calls.append({
                'id': call['id'],
                'tool': call['tool'],
                'state': call['state'],
                'duration_s': dur,
                'error_code': call['error_code'],
            })
        jobs = review_jobs(self.worker.router, cid, run_id)
        job_items = []
        for job in jobs:
            preview = self.worker.router.jobs.preview(job['job_id'])
            out = shape_output(preview['head'], preview['tail'], preview['omitted_chars'])['output']
            job_items.append({
                'job_id': job['job_id'],
                'state': job['state'],
                'exit_code': job['exit_code'],
                'output': out,
            })
        return {
            'id': run_id,
            'state': run['state'],
            'label': RUN_STATES.get(run['state'], run['state']),
            'origin': run['origin'],
            'created': run['created'],
            'toolCalls': tool_calls,
            'files': self._run_files(cid, run_id, run['state']),
            'jobs': job_items,
        }

    def build_state(self) -> dict:
        """Assemble the full UI snapshot dictionary for the web frontend."""
        cid = self._valid_cid(self.current_id)
        if cid != self.current_id:
            self.current_id = cid
        rows_overview = work_rows(self.worker)
        status_by_id = {r['id']: r for r in rows_overview}
        remotes = remote_sources(self.catalog)
        live_ids = set(self.worker.live_chat_ids()) if hasattr(self.worker, 'live_chat_ids') else set()
        voice_active = bool(self.worker.voice_active or (self.worker.voice_future and not self.worker.voice_future.done()))
        voice_cid = getattr(self.worker.voice, 'conversation_id', None) if voice_active else None
        voice_muted = bool(self.worker.voice and self.worker.voice.audio and self.worker.voice.audio.muted)

        label = connection_label(self.connection_text) or ('Connected' if self.connection_text.startswith(('Connected', 'New conversation ready')) else 'Offline')
        core = self.worker.core
        muse_name = getattr(getattr(core, 'session', None), 'muse_name', None) or 'Atlas'

        rc = get_remote_mode(self.catalog)
        specs = self.worker.router.connection_specs
        needs_desktop_reconnect = bool(rc['enabled'] and rc['profile'] == 'desktop' and specs is not None and 'desktop.act' not in specs)
        try:
            remote_target_title = self.catalog.conversation(rc['conversation_id'])['title']
        except ValueError:
            remote_target_title = 'Main Muse chat'

        def chat_entry(row: dict) -> dict:
            ov = status_by_id.get(row['id'], {})
            st = ov.get('state', 'Idle')
            is_working = st in ('Sending', 'Muse working', 'Local jobs running', 'Local work') or row['id'] in self.worker.pending_sends
            return {
                'id': row['id'],
                'title': row['title'],
                'projectId': row['project_id'],
                'status': st,
                'queued': ov.get('queued', 0),
                'isWorking': is_working,
                'isLive': row['id'] in live_ids,
                'isRemote': row['id'] in remotes,
                'isVoice': row['id'] == voice_cid,
                'remoteId': row.get('remote_id'),
            }

        all_chats = self.catalog.conversations()
        main_row = next((r for r in all_chats if r['id'] == 'main'), {'id': 'main', 'title': 'Main Muse chat', 'project_id': None, 'remote_id': None})
        main_ctx = self.catalog.context('main')
        main_info = {
            **chat_entry(main_row),
            'title': f'{muse_name} · Main',
            'workspaceName': main_ctx['project']['name'] if main_ctx['project'] else None,
            'workspaceRoot': main_ctx['project']['root'] if main_ctx['project'] else None,
        }

        projects_out = []
        by_project: dict[str | None, list[dict]] = {}
        android_chats = []
        live_chats = []
        for row in all_chats:
            if row['id'] == 'main':
                continue
            entry = chat_entry(row)
            by_project.setdefault(row['project_id'], []).append(entry)
            if entry['isRemote']:
                android_chats.append(entry)
            if entry['isWorking'] or entry['isLive'] or entry['isVoice'] or entry['queued'] > 0:
                live_chats.append(entry)

        for proj in self.catalog.projects():
            projects_out.append({
                'id': proj['id'],
                'name': proj['name'],
                'root': proj['root'],
                'chats': by_project.get(proj['id'], []),
            })

        cur_row = self.catalog.conversation(cid)
        cur_ctx = self.catalog.context(cid)
        policy = self.worker.router.execution.policy(cid)
        img_draft = self.worker.attachments.draft(cid)
        doc_drafts = self.worker.router.artifacts.drafts(cid)
        all_msgs = self.catalog.messages(cid)
        total_msgs = len(all_msgs)
        msg_limit = max(120, int(self._msg_limit))
        visible_msgs = all_msgs[-msg_limit:] if total_msgs > msg_limit else all_msgs
        att_rows = self.catalog.rows(
            'SELECT message_id, filename FROM message_images WHERE conversation_id=?',
            (cid,),
        )
        att_by_msg = {r['message_id']: r['filename'] for r in att_rows}
        msgs = []
        for m in visible_msgs:
            msgs.append({
                'id': m['id'],
                'role': muse_name if m['role'] == 'Muse' else 'You',
                'rawRole': m['role'],
                'text': m['text'],
                'created': m['created'],
                'attachmentName': att_by_msg.get(m['id']) if m['role'] == 'You' else None,
            })

        runs = review_runs(self.worker.router, cid)
        latest_run = self._run_summary(cid, runs[0]) if runs else None
        q_rows = self.worker.queue.rows(cid) if cid != 'main' else []
        try:
            terms = self.worker.router.terminals.list(cid)
        except Exception:
            terms = []

        voice_target_title = None
        if voice_cid:
            try:
                voice_target_title = self.catalog.conversation(voice_cid)['title']
            except ValueError:
                voice_target_title = voice_cid

        return {
            'theme': self.ui_theme,
            'avatarUrl': self.avatar_data_url(),
            'connection': {
                'label': label,
                'detail': self.connection_text,
                'connected': label == 'Connected',
                'connecting': label == 'Connecting…',
                'museName': muse_name,
            },
            'paused': bool(self.worker.router.execution.paused),
            'remoteMode': {
                **rc,
                'targetTitle': remote_target_title,
                'needsDesktopReconnect': needs_desktop_reconnect,
            },
            'voice': {
                'active': voice_active,
                'muted': voice_muted,
                'conversationId': voice_cid,
                'conversationTitle': voice_target_title,
                'canStartInCurrent': cid != 'main',
            },
            'liveSlots': {'used': len(live_ids), 'limit': 3, 'ids': sorted(live_ids)},
            'activityText': self.activity_text,
            'sidebar': {
                'main': main_info,
                'live': live_chats,
                'android': android_chats,
                'projects': projects_out,
                'standalone': by_project.get(None, []),
            },
            'current': {
                'id': cid,
                'title': f'{muse_name} · Main' if cid == 'main' else cur_row['title'],
                'isMain': cid == 'main',
                'isRemote': cid in remotes,
                'remoteId': cur_row.get('remote_id'),
                'project': cur_ctx['project'],
                'mode': policy['profile'],
                'draft': self.catalog.draft(cid),
                'pendingSend': cid in self.worker.pending_sends,
                'attachments': {
                    'image': {'filename': img_draft.filename} if img_draft else None,
                    'documents': [{'id': d['id'], 'filename': d['filename'], 'kind': d['kind']} for d in doc_drafts],
                },
                'messages': msgs,
                'totalMessages': total_msgs,
                'hasEarlierMessages': total_msgs > msg_limit,
                'latestRun': latest_run,
                'runs': [
                    {'id': r['id'], 'state': r['state'], 'label': RUN_STATES.get(r['state'], r['state']), 'origin': r['origin'], 'created': r['created']}
                    for r in runs[:15]
                ],
                'plan': {'goal': cur_ctx['goal'], 'goalState': cur_ctx['goal_state'], 'plan': cur_ctx['plan']},
                'tasks': self.worker.router.tasks.list(cid),
                'queue': {
                    'enabled': cid in self.worker.queue.enabled,
                    'held': cid in self.worker.queue.held,
                    'items': [
                        {'id': r['id'], 'text': r['text'], 'state': r['state'], 'filename': r['filename'], 'run_id': r['run_id']}
                        for r in q_rows[:50]
                    ],
                },
                'artifacts': self.worker.router.artifacts.list(cid),
            },
            'overview': rows_overview,
            'terminals': [
                {
                    'terminal_id': t['terminal_id'],
                    'state': t['state'],
                    'program': t['program'],
                    'output': t['output'][-12000:],
                    'exit_code': t['exit_code'],
                }
                for t in terms[:6]
            ],
            'settings': {
                'windowsOcr': bool(self.catalog.preference('windows_ocr', default=True)),
                'companionVisible': bool(hasattr(self.window, 'companion') and not self.window.companion.isHidden()),
                'syncedAvatarAvailable': synced_asset_root(self.worker.store.directory) is not None,
                'useSyncedAvatar': bool(self.catalog.preference('atlas_use_synced', default=True)),
                'companion': get_companion_settings(self.catalog),
                'hasBusinessPages': getattr(self.window, 'business_pages', None) is not None,
            },
        }

    # --- QWebChannel Slots ---

    @Slot(result=str)
    def getState(self) -> str:
        payload = json.dumps(self.build_state(), ensure_ascii=False)
        self._last_snapshot_json = payload
        return payload

    @Slot(str, result=str)
    def selectConversation(self, cid: str) -> str:
        try:
            target = self._valid_cid(cid)
            if target != self.current_id:
                self._msg_limit = 120
            self.current_id = target
            self.catalog.preference('last_conversation', target)
            self.worker.select(target)
            self.schedule_emit()
            return _ok(conversation_id=target)
        except Exception as exc:
            return _err(exc)

    @Slot(str, result=str)
    def loadEarlierMessages(self, cid: str) -> str:
        if cid == self.current_id:
            self._msg_limit += 120
            self.schedule_emit()
        return _ok(limit=self._msg_limit)

    @Slot(result=str)
    def openBusinessPages(self) -> str:
        dock = getattr(self.window, 'business_pages', None)
        if dock is None:
            return _err('No business pages configured')
        dock.show()
        dock.raise_()
        self.schedule_emit()
        return _ok()

    @Slot(str, result=str)
    def newConversation(self, project_id: str) -> str:
        try:
            pid = project_id or None
            if pid is None and self.current_id != 'main':
                pid = self.catalog.conversation(self.current_id)['project_id']
            conv = self.catalog.create_conversation('New conversation', pid)
            self.current_id = conv['id']
            self.catalog.preference('last_conversation', conv['id'])
            self.worker.select(conv['id'])
            self.schedule_emit()
            return _ok(conversation=conv)
        except Exception as exc:
            return _err(exc)

    @Slot(result=str)
    def createProjectDialog(self) -> str:
        try:
            root = QFileDialog.getExistingDirectory(self.window, 'Choose project folder')
            if not root:
                return _ok(cancelled=True)
            path = Path(root).resolve()
            existing = next((p for p in self.catalog.projects() if Path(p['root']).resolve() == path), None)
            project = existing or self.catalog.create_project(path.name, str(path))
            conv = self.catalog.create_conversation(project['name'], project['id'])
            self.current_id = conv['id']
            self.catalog.preference('last_conversation', conv['id'])
            self.worker.select(conv['id'])
            self.schedule_emit()
            return _ok(project=project, conversation=conv)
        except Exception as exc:
            return _err(exc)

    @Slot(str, str, result=str)
    def attachWorkspace(self, cid: str, project_id: str) -> str:
        try:
            from ..workspace_binding import bind_workspace
            res = bind_workspace(self.worker.router, cid, project_id)
            self.schedule_emit()
            return _ok(**res)
        except Exception as exc:
            return _err(exc)

    @Slot(str, result=str)
    def createWorkspaceFromFolder(self, cid: str) -> str:
        try:
            root = QFileDialog.getExistingDirectory(self.window, 'Choose folder for this conversation')
            if not root:
                return _ok(cancelled=True)
            path = Path(root).resolve()
            existing = next((p for p in self.catalog.projects() if Path(p['root']).resolve() == path), None)
            project = existing or self.catalog.create_project(path.name, str(path))
            from ..workspace_binding import bind_workspace
            res = bind_workspace(self.worker.router, cid, project['id'])
            self.schedule_emit()
            return _ok(project=project, **res)
        except Exception as exc:
            return _err(exc)

    @Slot(str, str, result=str)
    def renameConversation(self, cid: str, title: str) -> str:
        try:
            self.catalog.rename_conversation(cid, title)
            self.schedule_emit()
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(str, result=str)
    def archiveConversation(self, cid: str) -> str:
        try:
            self.catalog.archive_conversation(cid, True)
            self.worker.queue.hold(cid)
            self.worker.router.vision.hold(cid)
            if self.current_id == cid:
                self.current_id = 'main'
                self.catalog.preference('last_conversation', 'main')
                self.worker.select('main')
            self.schedule_emit()
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(result=str)
    def listArchived(self) -> str:
        try:
            rows = [{'id': c['id'], 'title': c['title']} for c in self.catalog.conversations(True) if c['archived']]
            return _ok(archived=rows)
        except Exception as exc:
            return _err(exc)

    @Slot(str, result=str)
    def restoreConversation(self, cid: str) -> str:
        try:
            self.catalog.archive_conversation(cid, False)
            self.current_id = cid
            self.worker.select(cid)
            self.schedule_emit()
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(str, str, result=str)
    def saveDraft(self, cid: str, text: str) -> str:
        try:
            self.catalog.draft(cid, text)
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(str, str, result=str)
    def sendMessage(self, cid: str, text: str) -> str:
        try:
            img = self.worker.attachments.draft(cid)
            docs = self.worker.router.artifacts.drafts(cid)
            if not text.strip() and img is None and not docs:
                return _err('Message is empty')
            conv = self.catalog.conversation(cid)
            if cid != 'main' and conv['title'] == 'New conversation':
                title = text.strip().splitlines()[0][:70] if text.strip() else (img.filename if img else 'Attached files')
                self.catalog.rename_conversation(cid, title)
            self.catalog.draft(cid, text)
            if not self.worker.send(text, img, conversation_id=cid):
                return _err(self.activity_text or 'Could not send message')
            self.schedule_emit()
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(str, str, result=str)
    def queueMessage(self, cid: str, text: str) -> str:
        try:
            if cid == 'main':
                return _err('Use a project/dedicated chat to queue follow-ups')
            if self.worker.router.artifacts.drafts(cid):
                return _err('Send attached documents directly before queueing')
            img = self.worker.attachments.draft(cid)
            conv = self.catalog.conversation(cid)
            if conv['title'] == 'New conversation' and text.strip():
                self.catalog.rename_conversation(cid, text.strip().splitlines()[0][:70])
            self.worker.queue.add(cid, text, img)
            self.worker.attachments.draft(cid, clear=True)
            self.catalog.draft(cid, '')
            self.schedule_emit()
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(str, result=str)
    def pickImage(self, cid: str) -> str:
        try:
            filename, _ = QFileDialog.getOpenFileName(self.window, 'Attach image', '', 'Images (*.png *.jpg *.jpeg *.gif *.webp)')
            if not filename:
                return _ok(cancelled=True)
            from ..media import load_image
            self.worker.attachments.draft(cid, load_image(filename))
            self.schedule_emit()
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(str, result=str)
    def pickDocument(self, cid: str) -> str:
        try:
            filename, _ = QFileDialog.getOpenFileName(self.window, 'Attach document', '', 'Documents (*.txt *.md *.pdf *.docx *.json *.py *.log);;All files (*.*)')
            if not filename:
                return _ok(cancelled=True)
            meta = self.worker.router.artifacts.import_file(cid, filename)
            self.worker.router.artifacts.attach(cid, meta['id'])
            self.schedule_emit()
            return _ok(artifact=meta)
        except Exception as exc:
            return _err(exc)

    @Slot(str, str, str, result=str)
    def pasteImageDataUrl(self, cid: str, data_url: str, filename: str) -> str:
        try:
            if ',' not in data_url:
                return _err('Invalid image data')
            header, b64 = data_url.split(',', 1)
            mime = 'image/png'
            if ':' in header and ';' in header:
                mime = header.split(':', 1)[1].split(';', 1)[0]
            raw = base64.b64decode(b64)
            from ..media import from_bytes
            self.worker.attachments.draft(cid, from_bytes(raw, mime, filename or 'clipboard.png'))
            self.schedule_emit()
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(str, result=str)
    def removeAttachments(self, cid: str) -> str:
        try:
            self.worker.attachments.draft(cid, clear=True)
            self.worker.router.artifacts.clear_drafts(cid)
            self.schedule_emit()
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(str, str, result=str)
    def setMode(self, cid: str, profile: str) -> str:
        try:
            res = self.worker.router.set_profile(cid, profile)
            self.schedule_emit()
            return _ok(policy=res)
        except Exception as exc:
            return _err(exc)

    @Slot(bool, str, str, result=str)
    def setRemoteMode(self, enabled: bool, profile: str, target_cid: str) -> str:
        try:
            cfg = self.worker.router.set_remote_mode(
                enabled=enabled,
                profile=profile or None,
                conversation_id=target_cid or None,
            )
            self.schedule_emit()
            return _ok(config=cfg)
        except Exception as exc:
            return _err(exc)

    @Slot(result=str)
    def toggleWork(self) -> str:
        if self.worker.router.execution.paused:
            self.worker.resume_work()
        else:
            self.worker.stop_work()
        self.schedule_emit()
        return _ok(paused=self.worker.router.execution.paused)

    @Slot(result=str)
    def connectMuse(self) -> str:
        self.worker.connect()
        return _ok()

    @Slot(result=str)
    def disconnectMuse(self) -> str:
        self.worker.disconnect()
        return _ok()

    @Slot(result=str)
    def reconnectMuse(self) -> str:
        self.worker.reconnect()
        return _ok()

    @Slot(str, result=str)
    def startVoice(self, cid: str) -> str:
        target = cid or self.current_id
        if target == 'main':
            target = self.catalog.preference('atlas_voice_conversation', default='')
        if not target or target == 'main':
            return _err('Select a dedicated or project conversation for voice calls (Main stays text-only).')
        self.catalog.preference('atlas_voice_conversation', target)
        if not self.worker.start_voice(conversation_id=target):
            return _err('Connect to Muse before starting a voice call.')
        self.schedule_emit()
        return _ok()

    @Slot(result=str)
    def endVoice(self) -> str:
        self.worker.end_voice()
        self.schedule_emit()
        return _ok()

    @Slot(result=str)
    def toggleVoiceMute(self) -> str:
        muted = bool(self.worker.voice and self.worker.voice.audio and self.worker.voice.audio.muted)
        self.worker.mute_voice(not muted)
        self.schedule_emit()
        return _ok(muted=not muted)

    @Slot(result=str)
    def interruptVoice(self) -> str:
        self.worker.interrupt_voice()
        return _ok()

    @Slot(str, str, str, result=str)
    def linkRemoteChat(self, session_id: str, title: str, project_id: str) -> str:
        try:
            attached = self.worker.link_remote_chat(session_id, title or None, project_id or None)
            self.current_id = attached['id']
            self.catalog.preference('last_conversation', attached['id'])
            self.worker.select(attached['id'])
            self.schedule_emit()
            return _ok(conversation=attached)
        except Exception as exc:
            return _err(exc)

    @Slot(result=str)
    def syncRemoteChats(self) -> str:
        ok = self.worker.sync_remote_chats()
        return _ok() if ok else _err('Connect to Muse before syncing Android side-chats.')

    @Slot(result=str)
    def draftSideChatPrompt(self) -> str:
        prompt = side_chat_sync_prompt()
        self.catalog.draft('main', prompt)
        self.current_id = 'main'
        self.catalog.preference('last_conversation', 'main')
        self.schedule_emit()
        return _ok(prompt=prompt)

    @Slot(result=str)
    def syncAtlasAvatar(self) -> str:
        ok = self.worker.sync_avatar()
        return _ok() if ok else _err('Connect to Muse before syncing Atlas avatar.')

    @Slot(result=str)
    def draftAvatarPrompt(self) -> str:
        prompt = avatar_publish_prompt()
        self.catalog.draft('main', prompt)
        self.current_id = 'main'
        self.catalog.preference('last_conversation', 'main')
        self.schedule_emit()
        return _ok(prompt=prompt)

    @Slot(bool, result=str)
    def setUseSyncedAvatar(self, enabled: bool) -> str:
        self.catalog.preference('atlas_use_synced', bool(enabled))
        self._avatar_cache = None
        if hasattr(self.window, 'companion'):
            self.window.companion.set_use_synced(bool(enabled))
        self.schedule_emit()
        return _ok()

    @Slot(str, str, result=str)
    def getRunDetails(self, cid: str, run_id: str) -> str:
        try:
            run = self.worker.router.execution.run(cid, run_id)
            return _ok(run=self._run_summary(cid, run))
        except Exception as exc:
            return _err(exc)

    @Slot(str, str, str, result=str)
    def getFileDiff(self, cid: str, run_id: str, path: str) -> str:
        try:
            files = self._run_files(cid, run_id)
            match = next((f for f in files if f['path'] == path), None)
            if match and match['source'] == 'shadow_git':
                snap = self.worker.router.shadow.review(cid, run_id, path)
                diff = snap['edits'][0]['diff'] if snap and snap.get('edits') else 'Diff unavailable.'
            elif match and match['edit_id']:
                diff = self.worker.router.checkpoints.diff(cid, match['edit_id'])['diff']
            else:
                snap = self.worker.router.shadow.review(cid, run_id, path)
                diff = snap['edits'][0]['diff'] if snap and snap.get('edits') else 'Diff unavailable.'
            return _ok(diff=diff, path=path)
        except Exception as exc:
            return _err(exc)

    @Slot(str, str, str, str, result=str)
    def restoreFile(self, cid: str, run_id: str, path: str, edit_id: str) -> str:
        try:
            params = {'conversation_id': cid}
            if edit_id and not edit_id.startswith('shadow:'):
                params['edit_id'] = edit_id
            else:
                params['run'] = run_id
                params['path'] = path
            res = self.worker.router.call('change.restore', params, expected_conversation_id=cid)
            if not res.get('ok'):
                return _err(res.get('error', {}).get('message', 'Restore refused'))
            self._push_toast(f'Restored {path}', 'success')
            self.schedule_emit()
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(str, str, str, str, result=str)
    def savePlan(self, cid: str, goal: str, goal_state: str, plan_text: str) -> str:
        try:
            self.catalog.plan(cid, plan_text, goal, goal_state)
            self._push_toast('Plan saved', 'success')
            self.schedule_emit()
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(str, result=str)
    def continueGoal(self, cid: str) -> str:
        try:
            ctx = self.catalog.context(cid)
            if not ctx['goal']:
                return _err('Set a goal in Plan first')
            if self.worker.router.paused:
                return _err('Resume work before continuing the goal')
            self.catalog.plan(cid, state='active')
            self.worker.conversation_id = cid
            self.worker.run_goal()
            self.schedule_emit()
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(str, result=str)
    def resumeQueue(self, cid: str) -> str:
        try:
            self.worker.queue.resume(cid)
            self.schedule_emit()
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(str, result=str)
    def holdQueue(self, cid: str) -> str:
        try:
            self.worker.queue.hold(cid)
            self.schedule_emit()
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(str, str, result=str)
    def cancelQueued(self, cid: str, req_id: str) -> str:
        try:
            self.worker.queue.cancel(cid, req_id)
            self.schedule_emit()
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(str, str, str, result=str)
    def editQueued(self, cid: str, req_id: str, text: str) -> str:
        try:
            self.worker.queue.edit(cid, req_id, text)
            self.schedule_emit()
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(str, str, str, result=str)
    def createWorktree(self, cid: str, branch: str, base: str) -> str:
        try:
            params = {'conversation_id': cid, 'branch': branch}
            if base.strip():
                params['base'] = base.strip()
            res = self.worker.router.call('git.worktree.create', params, expected_conversation_id=cid)
            if not res.get('ok'):
                return _err(res.get('error', {}).get('message', 'Worktree failed'))
            new_cid = res['payload']['conversation']['id']
            self.current_id = new_cid
            self.catalog.preference('last_conversation', new_cid)
            self.worker.select(new_cid)
            self.schedule_emit()
            return _ok(conversation_id=new_cid)
        except Exception as exc:
            return _err(exc)

    @Slot(str, str, result=str)
    def handoffChat(self, cid: str, title: str) -> str:
        try:
            params = {'conversation_id': cid}
            if title.strip():
                params['title'] = title.strip()
            res = self.worker.router.call('conversation.handoff', params, expected_conversation_id=cid)
            if not res.get('ok'):
                return _err(res.get('error', {}).get('message', 'Handoff failed'))
            new_cid = res['payload']['conversation']['id']
            self.current_id = new_cid
            self.catalog.preference('last_conversation', new_cid)
            self.worker.select(new_cid)
            self.schedule_emit()
            return _ok(conversation_id=new_cid)
        except Exception as exc:
            return _err(exc)

    @Slot(str, str, result=str)
    def listWorkspaceFiles(self, cid: str, query: str) -> str:
        try:
            project = self.catalog.context(cid)['project']
            if not project:
                return _ok(files=[])
            q = query.strip().casefold()
            files = [f for f in list_workspace_files(project['root']) if not q or q in f.casefold()][:15]
            return _ok(files=files)
        except Exception as exc:
            return _err(exc)

    @Slot(str, result=str)
    def terminalStart(self, cid: str) -> str:
        try:
            exe = shutil.which('powershell.exe')
            if not exe:
                return _err('PowerShell executable not found')
            res = self.worker.router.call(
                'terminal.open',
                {'conversation_id': cid, 'shell': 'powershell'},
                expected_conversation_id=cid,
            )
            if not res.get('ok'):
                return _err(res.get('error', {}).get('message', 'Could not start terminal'))
            self.schedule_emit()
            return _ok(terminal=res['payload'])
        except Exception as exc:
            return _err(exc)

    @Slot(str, str, str, result=str)
    def terminalSend(self, cid: str, term_id: str, text: str) -> str:
        try:
            res = self.worker.router.call(
                'terminal.send',
                {'conversation_id': cid, 'terminal_id': term_id, 'text': text},
                expected_conversation_id=cid,
            )
            if not res.get('ok'):
                return _err(res.get('error', {}).get('message', 'Terminal send failed'))
            self.schedule_emit()
            return _ok(terminal=res['payload'])
        except Exception as exc:
            return _err(exc)

    @Slot(str, str, result=str)
    def terminalStop(self, cid: str, term_id: str) -> str:
        try:
            res = self.worker.router.call(
                'terminal.close',
                {'conversation_id': cid, 'terminal_id': term_id},
                expected_conversation_id=cid,
            )
            if not res.get('ok'):
                return _err(res.get('error', {}).get('message', 'Terminal stop failed'))
            self.schedule_emit()
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(str, result=str)
    def setTheme(self, theme: str) -> str:
        chosen = 'light' if theme == 'light' else 'dark'
        self.ui_theme = chosen
        self.catalog.preference('ui_theme', chosen)
        self._avatar_cache = None
        if hasattr(self.window, 'apply_native_theme'):
            self.window.apply_native_theme(chosen)
        self.schedule_emit()
        return _ok(theme=chosen)

    @Slot(bool, result=str)
    def setWindowsOcr(self, enabled: bool) -> str:
        self.catalog.preference('windows_ocr', bool(enabled))
        self.worker.router.desktop.ocr_enabled = bool(enabled)
        self.schedule_emit()
        return _ok(enabled=bool(enabled))

    @Slot(result=str)
    def toggleCompanion(self) -> str:
        if hasattr(self.window, 'companion'):
            comp = self.window.companion
            if comp.isHidden():
                comp.present(explicit=True)
            else:
                comp.hide_companion()
        self.schedule_emit()
        return _ok()

    @Slot(str, result=str)
    def updateCompanionSettings(self, json_str: str) -> str:
        try:
            updates = json.loads(json_str) if json_str else {}
            before = get_companion_settings(self.catalog)
            saved = set_companion_settings(self.catalog, updates)
            if hasattr(self.window, 'companion'):
                self.window.companion.reload_settings()
            if (before['agency_enabled'] != saved['agency_enabled'] or (before['mode'] == 'parked') != (saved['mode'] == 'parked')):
                core = self.worker.core
                if core and core.session and core.session.registered.is_set():
                    self._push_toast('Reconnect to update registered Atlas companion tools.', 'info')
            self.schedule_emit()
            return _ok(companion=saved)
        except Exception as exc:
            return _err(exc)

    @Slot(result=str)
    def triggerLookHere(self) -> str:
        try:
            if hasattr(self.window, 'companion'):
                self.window.companion.trigger_look_here(source='ui')
            self.schedule_emit()
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(result=str)
    def companionHeadPat(self) -> str:
        try:
            if hasattr(self.window, 'companion'):
                self.window.companion.pat_head()
            return _ok()
        except Exception as exc:
            return _err(exc)

    @Slot(str, result=str)
    def openFolder(self, path: str) -> str:
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        return _ok()

    @Slot(str, result=str)
    def copyText(self, text: str) -> str:
        QApplication.clipboard().setText(text)
        self._push_toast('Copied to clipboard', 'success')
        return _ok()

    @Slot(str, result=str)
    def openPowerDialog(self, kind: str) -> str:
        try:
            self.window.open_power_dialog(kind)
            self.schedule_emit()
            return _ok()
        except Exception as exc:
            return _err(exc)
