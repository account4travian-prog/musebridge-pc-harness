"""Phase 2 companion tests: awareness engine, Look Here, voice reactivity, agency tools, and UI bridge."""
from __future__ import annotations

import asyncio
import json
import os
import struct
import time

os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from PIL import Image
import pytest
from PySide6.QtCore import QMimeData, QPoint, QRect, Qt, QUrl
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from musebridge.app import Window, Worker
from musebridge.companion_engine import (
    CompanionEngine,
    DesktopSnapshot,
    RectBox,
    WindowInfo,
    companion_agency_enabled,
    get_companion_settings,
    set_companion_settings,
)
from musebridge.companion_tools import COMPANION_TOOL_NAMES
from musebridge.look_here import WiggleDetector, capture_focus_region
from musebridge.modern_ui.bridge import HarnessBridge
from musebridge.storage import Store
from musebridge.voice import MutedAudio


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def test_companion_settings_validation_and_bounds(tmp_path):
    worker = Worker(Store(tmp_path / 'state'))
    try:
        defaults = get_companion_settings(worker.catalog)
        assert defaults['mode'] == 'copilot'
        assert defaults['playfulness'] == 'cozy'
        assert companion_agency_enabled(worker.catalog) is True

        saved = set_companion_settings(worker.catalog, {
            'mode': 'live',
            'playfulness': 'playful',
            'min_size': 10,
            'max_size': 999,
        })
        assert saved['mode'] == 'live'
        assert saved['min_size'] == 64
        assert saved['max_size'] == 280

        parked = set_companion_settings(worker.catalog, {'mode': 'parked'})
        assert parked['mode'] == 'parked'
        assert companion_agency_enabled(worker.catalog) is False
    finally:
        worker.close()


def test_engine_dodge_perch_multimonitor_and_fullscreen_duck():
    engine = CompanionEngine(144)
    engine.sync_position(100, 100)
    settings = {
        'mode': 'copilot',
        'playfulness': 'cozy',
        'dodge_cursor': True,
        'perch_windows': True,
        'follow_monitor': True,
        'duck_fullscreen': True,
        'min_size': 80,
        'max_size': 224,
    }
    mon1 = RectBox(0, 0, 1919, 1039)
    mon2 = RectBox(1920, 0, 3839, 1039)

    # First tick initializes last_cursor
    snap0 = DesktopSnapshot(cursor=(150, 150), idle_ms=100, screens=[mon1, mon2], available_screens=[mon1, mon2], foreground=None, now=1.0)
    engine.evaluate(snap0, settings, widget_size=(340, 162))

    # Moving cursor directly onto widget triggers dodge to farthest corner
    snap_dodge = DesktopSnapshot(cursor=(165, 165), idle_ms=200, screens=[mon1, mon2], available_screens=[mon1, mon2], foreground=None, now=3.0)
    dec_dodge = engine.evaluate(snap_dodge, settings, widget_size=(340, 162))
    assert dec_dodge['duck'] is False
    assert dec_dodge['perch'] == 'dodge'
    assert dec_dodge['target'] is not None
    tx, ty = dec_dodge['target']
    assert tx > 1000 and ty > 700

    # Window perching places Atlas along foreground window top edge
    engine.sync_position(100, 100)
    engine.has_target = False
    fg = WindowInfo(hwnd=123, title='Code Editor', rect=RectBox(300, 220, 1300, 900), is_fullscreen=False, is_own_process=False)
    snap_win = DesktopSnapshot(cursor=(50, 50), idle_ms=5000, screens=[mon1, mon2], available_screens=[mon1, mon2], foreground=fg, now=5.0)
    dec_perch = engine.evaluate(snap_win, settings, widget_size=(340, 162))
    assert dec_perch['perch'] == 'window'
    assert dec_perch['target'] is not None

    # Multi-monitor following shifts when cursor is on mon2 with no foreground window
    engine.sync_position(100, 100)
    engine.has_target = False
    snap_mon2 = DesktopSnapshot(cursor=(2500, 400), idle_ms=5000, screens=[mon1, mon2], available_screens=[mon1, mon2], foreground=None, now=7.0)
    dec_mon = engine.evaluate(snap_mon2, settings, widget_size=(340, 162))
    assert dec_mon['perch'] == 'monitor'
    assert dec_mon['target'][0] >= 1920

    # Fullscreen non-own app triggers duck=True
    fs_fg = WindowInfo(hwnd=999, title='Elden Ring', rect=RectBox(0, 0, 1919, 1079), is_fullscreen=True, is_own_process=False)
    snap_fs = DesktopSnapshot(cursor=(500, 500), idle_ms=100, screens=[mon1], available_screens=[mon1], foreground=fs_fg, now=9.0)
    dec_fs = engine.evaluate(snap_fs, settings, widget_size=(340, 162))
    assert dec_fs['duck'] is True

    # Manual drag sets override cooldown so engine does not fight user
    engine.notify_user_drag(420, 320, now=10.0)
    dec_cooldown = engine.evaluate(snap_win.__class__(cursor=(430, 330), idle_ms=100, screens=[mon1], available_screens=[mon1], foreground=fg, now=12.0), settings, widget_size=(340, 162))
    assert dec_cooldown['target'] is None


def test_wiggle_detector_positive_vs_linear_movement():
    det = WiggleDetector()
    # Linear sweep across the screen must NOT trigger wiggle
    for i in range(12):
        assert det.add_sample(100 + i * 40, 300, now=1.0 + i * 0.04) is None

    # Deliberate localized back-and-forth wiggle SHOULD trigger
    det.reset()
    xs = [500, 560, 495, 565, 490, 570, 495, 560]
    triggered = None
    for i, x in enumerate(xs):
        res = det.add_sample(x, 400 + (i % 2) * 8, now=10.0 + i * 0.05)
        if res is not None:
            triggered = res
            break
    assert triggered is not None
    assert 490 <= triggered[0] <= 570

    # Cooldown prevents immediate re-trigger
    for i, x in enumerate(xs):
        assert det.add_sample(x, 400, now=11.0 + i * 0.05) is None


def test_capture_focus_region_annotates_and_validates():
    src = Image.new('RGB', (1200, 800), (24, 30, 45))
    att, meta = capture_focus_region(450, 320, radius=240, window_title='MuseBridge - Main', source_image=src)
    assert att.mime_type in ('image/png', 'image/jpeg')
    assert len(att.data) > 200
    assert meta['cursor'] == (450, 320)
    assert 'MuseBridge - Main' in meta['caption']
    assert '(450, 320)' in meta['caption']


def test_muted_audio_emits_voice_levels():
    events = []
    loud = struct.pack('<' + 'h' * 160, *([3200] * 160))

    class FakeAudio:
        async def frames(self):
            yield loud

        def write(self, pcm):
            pass

        def flush(self):
            pass

        def close(self):
            pass

    muted = MutedAudio(FakeAudio(), on_level=lambda u, a, active: events.append((u, a, active)))

    async def exercise():
        async for frame in muted.frames():
            assert len(frame) == len(loud)
        muted._last_emit = 0.0
        muted.muted = True
        muted.frames  # attribute access sanity
        muted.write(loud)
        muted.close()

    asyncio.run(exercise())
    assert any(u > 0.3 and active for u, _a, active in events)
    assert any(a > 0.3 and active for _u, a, active in events)
    assert events[-1] == (0.0, 0.0, False)


def test_companion_tools_registration_clamping_rate_limit_and_stop_work(tmp_path):
    worker = Worker(Store(tmp_path / 'state'))
    try:
        commands = []
        worker.companion_command.connect(lambda action, payload: commands.append((action, payload)))

        # Registered when enabled (default copilot + agency_enabled=True)
        specs = worker.router.registration_specs()
        assert COMPANION_TOOL_NAMES.issubset(specs)

        cid = 'main'
        res_resize = worker.router.call('companion.resize', {'conversation_id': cid, 'size': 999}, expected_conversation_id=cid)
        assert res_resize['ok']
        assert res_resize['payload']['size'] == 224  # Clamped to owner max_size

        res_say = worker.router.call('companion.say', {'conversation_id': cid, 'text': '  Check   this out!  ', 'kind': 'sticky'}, expected_conversation_id=cid)
        assert res_say['ok']
        assert res_say['payload']['text'] == 'Check this out!'
        assert res_say['payload']['kind'] == 'sticky'

        res_pt = worker.router.call('companion.point', {'conversation_id': cid, 'x': 300, 'y': 240, 'label': 'Build Log'}, expected_conversation_id=cid)
        assert res_pt['ok']
        assert res_pt['payload']['label'] == 'Build Log'

        # Works even under read_only profile (safe UI-only effect)
        worker.router.set_profile(cid, 'read_only')
        res_emote = worker.router.call('companion.emote', {'conversation_id': cid, 'mood': 'curious'}, expected_conversation_id=cid)
        assert res_emote['ok']

        # Stop Work revokes companion.* immediately
        worker.stop_work()
        refused_stop = worker.router.call('companion.move', {'conversation_id': cid, 'anchor': 'top_left'}, expected_conversation_id=cid)
        assert not refused_stop['ok']
        worker.resume_work()

        # Disabled via agency_enabled=False removes from registration_specs and refuses calls
        set_companion_settings(worker.catalog, {'agency_enabled': False})
        assert COMPANION_TOOL_NAMES.isdisjoint(worker.router.registration_specs())
        refused_off = worker.router.call('companion.say', {'conversation_id': cid, 'text': 'hi'}, expected_conversation_id=cid)
        assert not refused_off['ok']

        # Re-enable and verify rate limiter
        set_companion_settings(worker.catalog, {'agency_enabled': True})
        worker.router.companion_tools._timestamps.clear()
        for _ in range(12):
            assert worker.router.call('companion.perch', {'conversation_id': cid}, expected_conversation_id=cid)['ok']
        rate_limited = worker.router.call('companion.perch', {'conversation_id': cid}, expected_conversation_id=cid)
        assert not rate_limited['ok']
        assert 'rate limit' in rate_limited['error']['message'].lower()
    finally:
        worker.close()


def test_companion_widget_drop_voice_pips_and_modern_bridge(tmp_path, qapp):
    worker = Worker(Store(tmp_path / 'state'))
    win = Window(worker)
    try:
        pet = win.companion
        pet.present(explicit=True)

        # Orbiting side-chat pips for active/remote side-chats keep transparent QPoint(2, 2) untouched
        from musebridge.remote_sync import attach_remote_conversation
        attach_remote_conversation(worker.catalog, 'remote-sess-99', 'Android Task')
        pet.refresh_chat_pips()
        assert any(not p.isHidden() for p in pet.chat_pips)
        assert not pet.mask().contains(QPoint(2, 2))

        # Drag-and-drop image, text, and document onto Atlas
        img = QImage(8, 8, QImage.Format.Format_ARGB32)
        img.fill(Qt.GlobalColor.cyan)
        mime_img = QMimeData()
        mime_img.setImageData(img)
        assert pet.handle_drop(mime_img)
        assert worker.attachments.draft('main') is not None

        doc_path = tmp_path / 'notes.md'
        doc_path.write_text('drop test doc', encoding='utf-8')
        mime_url = QMimeData()
        mime_url.setUrls([QUrl.fromLocalFile(str(doc_path))])
        assert pet.handle_drop(mime_url)
        assert len(worker.router.artifacts.drafts('main')) == 1

        mime_txt = QMimeData()
        mime_txt.setText('hello from drop')
        assert pet.handle_drop(mime_txt)
        assert 'hello from drop' in worker.catalog.draft('main')

        # Voice reactivity elevates copilot -> live during active call and restores on end
        assert pet.companion_settings['mode'] == 'copilot'
        pet.on_voice_levels(0.6, 0.2, True)
        assert pet.voice_active is True
        assert pet.companion_settings['mode'] == 'live'
        assert not pet.voice_bar.isHidden()
        pet.on_voice_levels(0.0, 0.0, False)
        assert pet.voice_active is False
        assert pet.companion_settings['mode'] == 'copilot'
        assert pet.voice_bar.isHidden()

        # Agent commands update spotlight, thought bubble, and bounded resize
        pet.handle_agent_command('say', {'text': 'Checking logs now', 'kind': 'bubble', 'duration_s': 3.0})
        assert not pet.bubble.isHidden() and pet.bubble.text == 'Checking logs now'
        pet.handle_agent_command('point', {'x': 120, 'y': 140, 'width': 160, 'height': 90, 'label': 'Errors', 'duration_s': 2.0})
        assert not pet.spotlight.isHidden()
        pet.handle_agent_command('resize', {'size': 184})
        assert pet.avatar_size == 184
        pet.handle_agent_command('stop', {})
        assert pet.bubble.isHidden() and pet.spotlight.isHidden()

        # Look Here captures and attaches offline when disconnected
        meta = pet.trigger_look_here(QPoint(200, 200), source='test', source_image=Image.new('RGB', (600, 500), 'navy'))
        assert meta is not None and meta['cursor'] == (200, 200)
        assert worker.attachments.draft('main') is not None

        # HarnessBridge exposes companion settings and persists updates
        bridge = HarnessBridge(win, worker)
        win.bridge = bridge
        win.is_modern_ui = True
        res = json.loads(bridge.updateCompanionSettings(json.dumps({'playfulness': 'playful', 'max_size': 240})))
        assert res['ok']
        assert res['companion']['playfulness'] == 'playful'
        assert res['companion']['max_size'] == 240
        snapshot_state = bridge.build_state()
        assert snapshot_state['settings']['companion']['playfulness'] == 'playful'

        # ThoughtBubble matches Obsidian Dark Modern UI theme even when atlas_dark is False
        assert pet.dark is False
        pet.handle_agent_command('say', {'text': 'Dark theme match check', 'kind': 'bubble'})
        assert pet.bubble.dark is True
    finally:
        win.worker.core = None
        win.companion.panel.input.setPlainText('')
        win.close()
        qapp.processEvents()


def test_fullscreen_candidate_rejects_desktop_shell_and_restores_after_duck(tmp_path, qapp):
    from musebridge.companion_engine import WS_CAPTION, is_fullscreen_candidate

    mon = (0, 0, 1920, 1080)
    assert is_fullscreen_candidate('Progman', False, mon, mon, style=0) is False
    assert is_fullscreen_candidate('WorkerW', False, mon, mon, style=0) is False
    assert is_fullscreen_candidate('Shell_TrayWnd', False, mon, mon, style=0) is False
    assert is_fullscreen_candidate('Chrome_WidgetWin_1', False, mon, mon, style=WS_CAPTION) is False
    assert is_fullscreen_candidate('UnityWndClass', True, mon, mon, style=0) is False
    assert is_fullscreen_candidate('UnityWndClass', False, mon, mon, style=0) is True
    assert is_fullscreen_candidate('UnrealWindow', False, (0, 0, 100, 100), mon, style=WS_CAPTION, notification_state=3) is True

    worker = Worker(Store(tmp_path / 'state'))
    win = Window(worker)
    try:
        pet = win.companion
        pet.present(explicit=True)
        pet.awareness_timer.start()
        mon_box = RectBox(0, 0, 1919, 1039)
        fs_win = WindowInfo(hwnd=555, title='Game', rect=RectBox(0, 0, 1919, 1079), is_fullscreen=True, is_own_process=False, window_class='UnityWndClass')
        snap_fs = DesktopSnapshot(cursor=(300, 300), idle_ms=100, screens=[mon_box], available_screens=[mon_box], foreground=fs_win, now=1.0)
        pet.engine_tick(snap_fs)
        assert pet.isHidden() and pet._ducked_hidden is True
        # Awareness timer MUST stay alive while ducked so Atlas reappears automatically when game exits
        assert pet.awareness_timer.isActive()

        normal_win = WindowInfo(hwnd=556, title='Browser', rect=RectBox(100, 100, 1200, 900), is_fullscreen=False, is_own_process=False, window_class='Chrome_WidgetWin_1')
        snap_norm = DesktopSnapshot(cursor=(300, 300), idle_ms=100, screens=[mon_box], available_screens=[mon_box], foreground=normal_win, now=2.0)
        pet.engine_tick(snap_norm)
        assert not pet.isHidden() and pet._ducked_hidden is False
    finally:
        win.worker.core = None
        win.companion.panel.input.setPlainText('')
        win.close()
        qapp.processEvents()


def test_aggregated_work_rows_and_bridge_message_windowing(tmp_path, qapp):
    from musebridge.overview_ui import work_rows

    worker = Worker(Store(tmp_path / 'state'))
    win = Window(worker)
    try:
        chat_run = worker.catalog.create_conversation('Working Chat')
        run_id = worker.router.execution.begin_run(chat_run['id'], 'message')
        worker.router.execution.state(chat_run['id'], run_id, 'acknowledged')

        chat_q = worker.catalog.create_conversation('Queued Chat')
        worker.queue.add(chat_q['id'], 'follow up task')

        rows = {r['id']: r for r in work_rows(worker)}
        assert rows[chat_run['id']]['state'] == 'Muse working'
        assert rows[chat_q['id']]['queued'] == 1

        # Seed > 140 messages in main and check bridge windowing + loadEarlierMessages
        for i in range(150):
            worker.catalog.message('main', f'm-{i}', 'You' if i % 2 == 0 else 'Muse', f'msg {i}')
        bridge = HarnessBridge(win, worker)
        win.bridge = bridge
        bridge.selectConversation('main')
        s1 = bridge.build_state()['current']
        assert s1['totalMessages'] == 150
        assert len(s1['messages']) == 120
        assert s1['hasEarlierMessages'] is True
        assert s1['messages'][-1]['text'] == 'msg 149'

        bridge.loadEarlierMessages('main')
        s2 = bridge.build_state()['current']
        assert len(s2['messages']) == 150
        assert s2['hasEarlierMessages'] is False
    finally:
        win.worker.core = None
        win.companion.panel.input.setPlainText('')
        win.close()
        qapp.processEvents()
