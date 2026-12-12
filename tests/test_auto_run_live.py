import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from musebridge import auto_run
from musebridge.app import Worker
from musebridge.catalog import Catalog
from musebridge.request_queue import RequestQueue


def test_enabled_background_auto_run_opens_and_sends(tmp_path):
    async def scenario():
        catalog = Catalog(tmp_path)
        cid = catalog.create_conversation('Background jobs')['id']
        queue = RequestQueue(catalog)
        auto_run.set_auto_run(catalog, cid, True)
        queue.add(cid, 'job', resume=False)
        auto_run.tick(SimpleNamespace(catalog=catalog, queue=queue))
        ready = set()
        async def ensure(chat):
            ready.add(chat)
        registered = asyncio.Event()
        registered.set()
        core = SimpleNamespace(parallel_enabled=True, live_chats=SimpleNamespace(ensure=ensure),
            chat_ready=lambda chat: chat in ready, run_tracker=None,
            session=SimpleNamespace(registered=registered), send=AsyncMock(return_value={}))
        signal = SimpleNamespace(emit=lambda *_: None)
        router = SimpleNamespace(paused=False, execution=SimpleNamespace(active_run=lambda _: False, generation=0),
            finish_line=SimpleNamespace(delivery_allowed=lambda *_: True), catalog=catalog)
        worker = SimpleNamespace(core=core, catalog=catalog, router=router, queue=queue,
            goal_future=None, voice_active=False, pending_sends=set(), activity=signal,
            send_state=signal, send_visual_feedback=AsyncMock(return_value=False))
        worker.queue_send_guard = lambda chat, stamp: Worker.queue_send_guard(worker, chat, stamp)
        try:
            await Worker.drive_conversation(worker, cid)
            core.send.assert_awaited_once()
            assert queue.rows(cid)[0]['state'] == 'acknowledged'
        finally:
            catalog.close()
    asyncio.run(scenario())


def test_read_only_status_reports_policy_and_queue(tmp_path):
    catalog = Catalog(tmp_path)
    cid = catalog.create_conversation('Status jobs')['id']
    disabled = catalog.create_conversation('Disabled')['id']
    queue = RequestQueue(catalog)
    auto_run.set_auto_run(catalog, cid, True)
    auto_run.set_auto_run(catalog, disabled, False)
    queue.add(cid, 'unknown')
    entry = queue.claim(cid)
    queue.settle(cid, entry['id'], 'unknown')
    queue.add(cid, 'pending', resume=False)
    readonly = auto_run.ReadOnlyCatalog(tmp_path / 'harness.sqlite')
    try:
        rows = {row['conversation_id']: row for row in auto_run.status(readonly)}
        assert rows[cid]['enabled'] and rows[cid]['pending'] == 1
        assert rows[cid]['unknown'] == 1 and rows[cid]['decision'][0] == 'hold'
        assert rows[disabled]['enabled'] is False and rows[disabled]['decision'] is None
        import sqlite3
        import pytest
        with pytest.raises(sqlite3.OperationalError):
            readonly.db.execute("DELETE FROM preferences")
    finally:
        readonly.db.close()
        catalog.close()


def test_background_open_respects_auto_run_gates_and_reports_limit(tmp_path):
    async def scenario():
        catalog = Catalog(tmp_path)
        cid = catalog.create_conversation('Jobs')['id']
        queue = RequestQueue(catalog)
        queue.add(cid, 'pending')
        signal_messages = []
        signal = SimpleNamespace(emit=lambda message, *args: signal_messages.append(message))
        registered = asyncio.Event()
        registered.set()
        ensure = AsyncMock(side_effect=ValueError('No live chat slot'))
        core = SimpleNamespace(parallel_enabled=True, live_chats=SimpleNamespace(ensure=ensure),
            chat_ready=lambda _: False, run_tracker=None,
            session=SimpleNamespace(registered=registered), send=AsyncMock())
        router = SimpleNamespace(paused=False, execution=SimpleNamespace(active_run=lambda _: False),
            vision=SimpleNamespace(hold=lambda *_: None))
        worker = SimpleNamespace(core=core, catalog=catalog, router=router, queue=queue,
            goal_future=None, voice_active=False, pending_sends=set(), activity=signal, send_state=signal)
        try:
            await Worker.drive_conversation(worker, cid)
            ensure.assert_not_awaited()
            auto_run.set_auto_run(catalog, cid, True)
            await Worker.drive_conversation(worker, cid)
            await Worker.drive_conversation(worker, cid)
            assert ensure.await_count == 1
            events = catalog.rows("SELECT kind,data FROM events WHERE kind='auto_run.waiting'")
            assert len(events) == 1 and 'No live chat slot' in events[0]['data']
            core.send.assert_not_awaited()
            assert queue.rows(cid)[0]['state'] == 'pending'
            catalog.archive_conversation(cid)
            await Worker.drive_conversation(worker, cid)
            assert cid in queue.held
        finally:
            catalog.close()
    asyncio.run(scenario())


def test_unknown_or_cap_prevents_background_open(tmp_path):
    async def scenario():
        catalog = Catalog(tmp_path)
        cid = catalog.create_conversation('Jobs')['id']
        queue = RequestQueue(catalog)
        auto_run.set_auto_run(catalog, cid, True, per_hour=1)
        queue.add(cid, 'first')
        entry = queue.claim(cid)
        queue.settle(cid, entry['id'], 'acknowledged')
        queue.add(cid, 'second')
        ensure = AsyncMock()
        core = SimpleNamespace(parallel_enabled=True, live_chats=SimpleNamespace(ensure=ensure),
            chat_ready=lambda _: False)
        worker = SimpleNamespace(core=core, catalog=catalog, queue=queue)
        try:
            await Worker.drive_conversation(worker, cid)
            ensure.assert_not_awaited()
            assert cid in queue.held
        finally:
            catalog.close()
    asyncio.run(scenario())
