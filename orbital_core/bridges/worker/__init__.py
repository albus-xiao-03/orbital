"""``orbital-report``: the helper a task's commands run to report to ORBITAL through the
executor's worker socket (R2 sections 6.4, 7.3, 7.4).

It runs as the tool user under the task's capability, and depends only on ``models`` and
the client's transport helpers (section 9).
"""
