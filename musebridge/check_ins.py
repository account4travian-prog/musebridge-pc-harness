"""MB-47 check-ins (CardAssistant plan module 14, MB-P4): a business profile's schedule queues one short notice
into one of its conversations, so Atlas looks at the business on a rhythm without being asked.

Stored by profile install as the preference `check_ins:<profile id>`:
  [{"key": "events", "conversation_id": "...", "every_minutes": 30, "from": "08:00", "to": "22:00",
    "per_day": 30, "text": "..."}]
Each slot (a check-in key plus the start of its time slot) is queued at most once (the queue's automatic_request
key), at most `per_day` a local day, only inside the from/to window, and never while the conversation already
has a pending request (a check-in waits rather than piling up). Nothing here knows about cards or eBay.
"""
import time
from datetime import datetime

KEY = 'check_ins:'
TICK_MS = 60000


def _minutes(text):
    hours, minutes = str(text).split(':')
    value = int(hours) * 60 + int(minutes)
    if not 0 <= value <= 24 * 60:
        raise ValueError('bad time')
    return value


def valid(entry):
    try:
        return (isinstance(entry.get('conversation_id'), str) and entry['conversation_id'] != 'main'
                and type(entry.get('every_minutes')) is int and entry['every_minutes'] >= 5
                and type(entry.get('per_day')) is int and entry['per_day'] >= 1
                and isinstance(entry.get('text'), str) and 0 < len(entry['text']) <= 2000
                and _minutes(entry.get('from', '00:00')) < _minutes(entry.get('to', '24:00'))
                and isinstance(entry.get('key'), str) and entry['key'])
    except (ValueError, TypeError, AttributeError):
        return False


def schedules(catalog):
    out = []
    for row in catalog.rows("SELECT key, value FROM preferences WHERE key LIKE ?", (KEY + '%',)):
        import json
        try:
            entries = json.loads(row['value'])
        except ValueError:
            continue
        profile = row['key'][len(KEY):]
        out.extend((profile, entry) for entry in entries if isinstance(entry, dict) and valid(entry))
    return out


def _queued_today(catalog, prefix, day):
    return catalog.rows("SELECT count(*) AS n FROM request_queue_v1 WHERE automatic_request LIKE ?",
                        (prefix + day + '%',))[0]['n']


def tick(worker, now=None):
    """Queue the check-ins that are due. Returns the automatic_request keys queued."""
    catalog, queue = worker.catalog, worker.queue
    moment = datetime.fromtimestamp(now if now is not None else time.time())
    minute = moment.hour * 60 + moment.minute
    day = moment.strftime('%Y-%m-%d')
    queued = []
    for profile, entry in schedules(catalog):
        cid = entry['conversation_id']
        try:
            conversation = catalog.conversation(cid)
        except ValueError:
            continue
        if conversation['archived']:
            continue
        start, end = _minutes(entry.get('from', '00:00')), _minutes(entry.get('to', '24:00'))
        if not start <= minute < end:
            continue
        prefix = f"checkin:{profile}:{entry['key']}:"
        if _queued_today(catalog, prefix, day) >= entry['per_day']:
            continue
        if queue.has_pending(cid):
            continue
        slot = start + ((minute - start) // entry['every_minutes']) * entry['every_minutes']
        key = f'{prefix}{day}T{slot // 60:02d}{slot % 60:02d}'
        if catalog.rows('SELECT id FROM request_queue_v1 WHERE automatic_request=?', (key,)):
            continue
        queue.add(cid, '[Check-in] ' + entry['text'], automatic_request=key, resume=True)
        queued.append(key)
    return queued


def install_check_ins(parent, worker, interval_ms=TICK_MS):
    from PySide6.QtCore import QTimer
    timer = QTimer(parent)
    timer.setInterval(interval_ms)

    def run():
        try:
            tick(worker)
        except Exception:
            pass
    timer.timeout.connect(run)
    timer.start()
    return timer
