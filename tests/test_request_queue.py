import asyncio
from concurrent.futures import ThreadPoolExecutor
import threading
import pytest
from musebridge.catalog import Catalog
from musebridge.request_queue import RequestQueue,send_next


def test_queue_orders_edits_and_cancels_without_cross_chat_access(tmp_path):
    catalog=Catalog(tmp_path);cid=catalog.create_conversation('Queued')['id'];other=catalog.create_conversation('Other')['id']
    queue=RequestQueue(catalog)
    first=queue.add(cid,'first');second=queue.add(cid,'second')
    queue.edit(cid,second,'second revised')
    with pytest.raises(ValueError):queue.cancel(other,first)
    assert queue.claim(cid)['id']==first
    queue.settle(cid,first,'acknowledged','run')
    queue.cancel(cid,second)
    assert queue.claim(cid) is None
    assert [r['state'] for r in queue.rows(cid)]==['acknowledged','cancelled']
    with pytest.raises(ValueError):queue.add('main','cannot infer main completion')
    catalog.close()


def test_restart_holds_pending_and_unknown_requests_are_never_auto_replayed(tmp_path):
    catalog=Catalog(tmp_path);cid=catalog.create_conversation('Queue')['id'];queue=RequestQueue(catalog)
    first=queue.add(cid,'sent but no response');queue.claim(cid);second=queue.add(cid,'still pending');catalog.close()
    catalog=Catalog(tmp_path);queue=RequestQueue(catalog)
    assert queue.claim(cid) is None
    assert [r['state'] for r in queue.rows(cid)]==['unknown','pending']
    queue.resume(cid);assert queue.claim(cid)['id']==second
    catalog.close()


def test_queue_rows_keep_unresolved_requests_after_history_fills_the_view(tmp_path):
    catalog=Catalog(tmp_path)
    try:
        cid=catalog.create_conversation('Queue history')['id']
        queue=RequestQueue(catalog)
        uncertain=queue.add(cid,'First request')
        queue.claim(cid)
        queue.settle(cid,uncertain,'unknown')
        for i in range(205):
            queue.cancel(cid,queue.add(cid,f'Cancelled {i}',resume=False))
        pending=queue.add(cid,'Recent follow-up',resume=False)
        rows=queue.rows(cid)
        assert len(rows)==200
        assert rows[0]['id']==uncertain and rows[-1]['id']==pending
        assert rows[-2]['text']=='Cancelled 204'
        assert queue.claim(cid) is None
    finally:
        catalog.close()


def test_cancelled_send_is_unknown_and_holds_following_requests(tmp_path):
    async def scenario():
        catalog=Catalog(tmp_path);cid=catalog.create_conversation('Queue')['id'];queue=RequestQueue(catalog)
        queue.add(cid,'first');queue.add(cid,'second');started=asyncio.Event();calls=[]
        async def send(*args):calls.append(args);started.set();await asyncio.Event().wait()
        task=asyncio.create_task(send_next(queue,cid,send));await started.wait();task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        assert len(calls)==1 and queue.claim(cid) is None
        assert [r['state'] for r in queue.rows(cid)]==['unknown','pending']
        catalog.close()
    asyncio.run(scenario())


def test_claim_refuses_held_even_if_also_enabled(tmp_path):
    catalog = Catalog(tmp_path)
    try:
        cid = catalog.create_conversation('Conflicting sets')['id']
        queue = RequestQueue(catalog)
        identifier = queue.add(cid, 'pending')
        queue.held.add(cid)
        assert cid in queue.enabled
        assert queue.claim(cid) is None
        assert queue.rows(cid)[0]['state'] == 'pending'
        queue.resume(cid)
        assert queue.claim(cid)['id'] == identifier
    finally:
        catalog.close()


def test_threaded_hold_versus_automatic_add_never_claims_after_hold(tmp_path):
    catalog = Catalog(tmp_path)
    try:
        cid = catalog.create_conversation('Concurrent queue')['id']
        queue = RequestQueue(catalog)
        adding_thread = [None]

        class PausingEnabled(set):
            def add(self, value):
                if threading.get_ident() == adding_thread[0]:
                    enabling.set()
                    assert release.wait(5)
                super().add(value)

        queue.enabled = PausingEnabled(queue.enabled)
        with ThreadPoolExecutor(max_workers=2) as pool:
            for index in range(50):
                queue.resume(cid)
                enabling = threading.Event()
                release = threading.Event()
                hold_started = threading.Event()
                hold_finished = threading.Event()

                def hold():
                    hold_started.set()
                    queue.hold(cid)
                    hold_finished.set()

                def add():
                    adding_thread[0] = threading.get_ident()
                    return queue.add(cid, 'automatic', automatic_run='run',
                                     automatic_request='race:' + str(index))

                added = pool.submit(add)
                try:
                    assert enabling.wait(5)
                    held = pool.submit(hold)
                    assert hold_started.wait(5)
                    # Force the old gap between the enable decision and set.add.
                    # Hold must wait, then win after this admission releases it.
                    assert not hold_finished.wait(.05)
                finally:
                    release.set()
                held.result(timeout=5)
                identifier = added.result(timeout=5)
                assert cid in queue.held and cid not in queue.enabled
                assert queue.claim(cid) is None
                queue.cancel(cid, identifier)
    finally:
        catalog.close()


@pytest.mark.parametrize('operation', ['add', 'resume', 'hold', 'claim'])
def test_queue_operations_wait_for_shared_lock(tmp_path, operation):
    catalog = Catalog(tmp_path)
    try:
        cid = catalog.create_conversation('Serialized queue')['id']
        queue = RequestQueue(catalog)
        queue.add(cid, 'pending')
        started = threading.Event()
        finished = threading.Event()

        def run():
            started.set()
            try:
                if operation == 'add':
                    queue.add(cid, 'followup', automatic_run='run')
                else:
                    getattr(queue, operation)(cid)
            finally:
                finished.set()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with queue.lock:
                future = pool.submit(run)
                assert started.wait(5)
                assert not finished.wait(.05)
            future.result(timeout=5)
            assert finished.is_set()
    finally:
        catalog.close()
