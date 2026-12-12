"""The executor's side of worker reporting (R2 sections 6.2, 6.4, 6.6, 7.3): the report store
and its outbox, the capabilities and their reporting window, speaker attribution through
``SO_PEERCRED`` and anchors, the progress rate, and payload checks. It depends only on
``models`` and ``bridges/utils.py``; the server wires it to the worker socket and to the
executor link's streams."""
