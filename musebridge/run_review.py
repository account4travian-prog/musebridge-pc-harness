"""Conversation-owned evidence used by the local Changes view."""

RUN_STATES = {
    'sending': 'Sending', 'acknowledged': 'Atlas working',
    'remote_finished': 'Turn ended', 'remote_reply_finished': 'Reply ended',
    'local': 'Local action running', 'succeeded': 'Local action finished',
    'failed': 'Failed', 'interrupted': 'Interrupted', 'unknown': 'Outcome uncertain',
}


def review_runs(router, cid):
    return router.catalog.rows("""
        SELECT id, project_id, origin, state, created FROM runs AS r
        WHERE conversation_id=? AND (
            origin!='tool'
            OR EXISTS (SELECT 1 FROM finish_changes_v1 WHERE run_id=r.id)
            OR EXISTS (SELECT 1 FROM run_job_links_v1 WHERE run_id=r.id)
        ) ORDER BY created DESC LIMIT 100
    """, (cid,))


def review_jobs(router, cid, run_id):
    """Use exact links and recover older checks only when their run is unambiguous."""
    rows = router.catalog.rows("""
        SELECT j.job_id FROM job_links AS j
        WHERE j.conversation_id=? AND (
            EXISTS (SELECT 1 FROM run_job_links_v1 WHERE job_id=j.job_id AND run_id=?)
            OR (
                NOT EXISTS (SELECT 1 FROM run_job_links_v1 WHERE job_id=j.job_id)
                AND EXISTS (
                    SELECT 1 FROM finish_checks_v1 AS c
                    JOIN finish_runs_v1 AS f ON f.request_id=c.request_id
                    WHERE c.job_id=j.job_id AND f.run_id=?
                    AND (SELECT count(*) FROM finish_runs_v1 WHERE request_id=f.request_id)=1
                )
            )
        ) ORDER BY j.rowid DESC LIMIT 30
    """, (cid, run_id, run_id))
    return router.jobs.review_summaries(row['job_id'] for row in rows)


def verification_label(feedback):
    remaining = feedback.get('unverified_changes', 0)
    changed = feedback.get('files_changed', 0)
    noun = 'request change' if changed == 1 else 'request changes'
    if remaining:
        return f'Checks needed for {remaining} of {changed} {noun}'
    if changed:
        return f'Checks cover {changed} {noun}'
    return 'No recorded request changes to check'
