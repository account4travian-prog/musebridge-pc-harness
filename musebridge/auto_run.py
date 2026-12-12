"""MB-45 auto-run conversations (CardAssistant plan module 14, MB-P2).

An auto-run conversation is one the owner (or an installed business profile) marked with the preference
`auto_run:<conversation id>`. Its queued inbox requests run without a Resume click, inside caps:

  {"enabled": true, "per_hour": 30, "per_day": 120, "failures_in_a_row": 3}

The policy, checked every tick:
  * never resume while the queue holds an `unknown` request (MuseBridge's no-ambiguous-replay rule wins);
  * hold, with an event saying why, when the hour's or day's acknowledged sends reach the cap, or when the last
    `failures_in_a_row` runs all ended failed, unknown or interrupted;
  * otherwise resume a held auto-run conversation so pending requests flow.
A pause for failures stays until the owner resumes the conversation by hand or turns auto-run off and on.
Nothing here knows about cards or eBay.
"""
import time

KEY = 'auto_run:'
STATE_KEY = 'auto_run_state:'
BAD_RUNS = ('failed', 'unknown', 'interrupted')
DEFAULTS = {'enabled': False, 'per_hour': 30, 'per_day': 120, 'failures_in_a_row': 3}
TICK_MS = 30000


def settings(catalog, cid):
    raw = catalog.preference(KEY + cid, default=None)
    if not isinstance(raw, dict):
        return None
    out = dict(DEFAULTS)
    for key, default in DEFAULTS.items():
        value = raw.get(key, default)
        if type(value) is not type(default) or (isinstance(value, int) and value < 0):
            value = default
        out[key] = value
    return out if out['enabled'] else None


def set_auto_run(catalog, cid, enabled, per_hour=30, per_day=120, failures_in_a_row=3):
    if cid == 'main':
        raise ValueError('Auto-run needs a dedicated conversation')
    catalog.conversation(cid)
    for value in (per_hour, per_day, failures_in_a_row):
        if type(value) is not int or value < 1:
            raise ValueError('Auto-run limits must be positive whole numbers')
    catalog.preference(KEY + cid, {'enabled': bool(enabled), 'per_hour': per_hour, 'per_day': per_day,
                                   'failures_in_a_row': failures_in_a_row})
    catalog.preference(STATE_KEY + cid, {'paused': None})
    catalog.event(cid, 'auto_run.set', {'enabled': bool(enabled)})


def auto_run_conversations(catalog):
    rows = catalog.rows("SELECT key FROM preferences WHERE key LIKE ?", (KEY + '%',))
    return [row['key'][len(KEY):] for row in rows]


def sends_since(catalog, cid, since):
    return catalog.rows("SELECT count(*) AS n FROM request_queue_v1 WHERE conversation_id=? "
                        "AND state='acknowledged' AND updated>=?", (cid, since))[0]['n']


def failures_in_a_row(catalog, cid, limit):
    try:
        runs = catalog.rows("SELECT state FROM runs WHERE conversation_id=? AND origin!='tool' "
                            "ORDER BY created DESC LIMIT ?", (cid, limit))
    except Exception:
        return 0
    count = 0
    for run in runs:
        if run['state'] not in BAD_RUNS:
            break
        count += 1
    return count


def has_unknown(catalog, cid):
    return bool(catalog.rows("SELECT id FROM request_queue_v1 WHERE conversation_id=? AND state='unknown' LIMIT 1",
                             (cid,)))


def decide(catalog, cid, policy, clock=time.time):
    """('resume' | 'hold' | 'wait', reason)."""
    now = clock()
    state = catalog.preference(STATE_KEY + cid, default={}) or {}
    if state.get('paused') == 'failures':
        return 'hold', 'paused after failed runs; resume it by hand to carry on'
    if has_unknown(catalog, cid):
        return 'hold', 'a request ended in an unknown state; the owner must check it'
    if failures_in_a_row(catalog, cid, policy['failures_in_a_row']) >= policy['failures_in_a_row']:
        return 'hold', f"the last {policy['failures_in_a_row']} runs failed"
    if sends_since(catalog, cid, now - 3600) >= policy['per_hour']:
        return 'wait', f"{policy['per_hour']} requests ran in the last hour"
    if sends_since(catalog, cid, now - 86400) >= policy['per_day']:
        return 'wait', f"{policy['per_day']} requests ran in the last day"
    return 'resume', ''


def tick(worker, clock=time.time):
    """One policy pass over every auto-run conversation. Returns {cid: (action, reason)}."""
    catalog, queue = worker.catalog, worker.queue
    done = {}
    for cid in auto_run_conversations(catalog):
        try:
            policy = settings(catalog, cid)
            conversation = catalog.conversation(cid)
        except ValueError:
            continue
        if policy is None or conversation['archived']:
            continue
        action, reason = decide(catalog, cid, policy, clock)
        state = catalog.preference(STATE_KEY + cid, default={}) or {}
        if action == 'resume':
            if cid in queue.held or cid not in queue.enabled:
                queue.resume(cid)
                catalog.event(cid, 'auto_run.resumed', {})
            if state.get('reason'):
                catalog.preference(STATE_KEY + cid, {'paused': None})
        else:
            if cid in queue.enabled or cid not in queue.held:
                queue.hold(cid)
            paused = 'failures' if 'failed' in reason else state.get('paused')
            if state.get('reason') != reason:
                catalog.preference(STATE_KEY + cid, {'paused': paused, 'reason': reason})
                catalog.event(cid, 'auto_run.held', {'reason': reason})
        done[cid] = (action, reason)
    return done


def owner_resumed(catalog, cid):
    """Called when the owner resumes an auto-run conversation by hand: clears a failure pause."""
    catalog.preference(STATE_KEY + cid, {'paused': None})


def install_auto_run(parent, worker, interval_ms=TICK_MS):
    """Start the policy timer in the GUI thread. Returns the QTimer."""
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
    QTimer.singleShot(0, run)
    return timer


def status(catalog):
    """Return a snapshot of persisted policy and queue state; runtime holds are not persisted."""
    result = []
    for cid in auto_run_conversations(catalog):
        try:
            conversation = catalog.conversation(cid)
        except ValueError:
            continue
        policy = settings(catalog, cid)
        counts = catalog.rows(
            "SELECT state, count(*) AS n FROM request_queue_v1 WHERE conversation_id=? "
            "AND state IN ('pending','unknown') GROUP BY state", (cid,))
        counts = {row['state']: row['n'] for row in counts}
        last = catalog.rows(
            "SELECT max(updated) AS last_sent FROM request_queue_v1 "
            "WHERE conversation_id=? AND state='acknowledged'", (cid,))[0]['last_sent']
        decision = decide(catalog, cid, policy) if policy else None
        result.append({'conversation_id': cid, 'title': conversation['title'],
                       'enabled': policy is not None, 'archived': bool(conversation['archived']),
                       'pending': counts.get('pending', 0), 'unknown': counts.get('unknown', 0),
                       'last_sent': last, 'decision': decision})
    return result


class ReadOnlyCatalog:
    """Minimal catalog interface backed by a read-only SQLite snapshot."""
    def __init__(self, path):
        import sqlite3
        from pathlib import Path
        uri = Path(path).resolve().as_uri() + '?mode=ro'
        self.db = sqlite3.connect(uri, uri=True)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA query_only=ON')
        self.db.execute('BEGIN')

    def rows(self, sql, args=()):
        return [dict(row) for row in self.db.execute(sql, args)]

    def preference(self, key, default=None):
        import json
        rows = self.rows('SELECT value FROM preferences WHERE key=?', (key,))
        return json.loads(rows[0]['value']) if rows else default

    def conversation(self, cid):
        rows = self.rows('SELECT * FROM conversations WHERE id=?', (cid,))
        if not rows:
            raise ValueError('Unknown conversation')
        return rows[0]


def main():
    import argparse
    import json
    from .storage import default_directory
    parser = argparse.ArgumentParser(description='Inspect persisted auto-run status without changing the catalog.')
    parser.add_argument('command', choices=['status'])
    parser.parse_args()
    catalog = ReadOnlyCatalog(default_directory() / 'harness.sqlite')
    try:
        print(json.dumps(status(catalog), indent=2))
    finally:
        catalog.db.close()


if __name__ == '__main__':
    main()
