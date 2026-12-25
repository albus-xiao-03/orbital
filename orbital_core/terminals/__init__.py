"""Terminals: a CLI in a PTY, its output, screen, input and window size (plan R3 6.1, R3-02).

``PtySession`` starts a program with a PTY as its controlling terminal, so Ctrl-C and
``SIGWINCH`` behave as in a real terminal; the relay's Codex TUI starts through the
trampoline (``python3 -m orbital_core.terminals.trampoline``). The launcher starts its
interactive Claude process with the PTY's slave as its controlling terminal itself, and
``PtySession.adopt`` takes that process. A reader thread appends what the program writes to
an ``OutputRing``: absolute offsets, bounded, 4 MiB by default, so a client reads from its
own offset and learns when that offset has expired.

The reader also gives each chunk to the terminal's ``ScreenModel`` (``screen_model``) under
the ring's lock, so the model has always consumed exactly the ring's bytes. A client whose
offset has expired gets the model's ``Snapshot`` (``screen_snapshot``), taken with the ring's
end: bytes that rebuild the screen in a fresh terminal, after which the client reads on from
that end. The model queues its answers to the program's queries, and ``TerminalReplies``
(``terminal_replies``) writes them back. The model also bounds the window size an owner
accepts (``window_fits``).

Each terminal has one writer at a time (``WriterState``, ``writer_state``). A command
touching the Claude terminal carries a ``TerminalFence`` (``terminal_fence``): the values its
sender saw, which must still match when it applies (plan R3 6.6). In the launcher, input
reaches the Claude process only through the terminal's ``InputArbiter`` (``input_arbiter``),
which rechecks the fence and the writer before each chunk and records each write in the
``WriteLedger`` (``write_ledger``) before its first byte (plan R3 6.10). The launcher
publishes the terminal's run (``TerminalRun``, ``terminal_status``) with its other facts;
``TerminalBinding`` (``terminal_binding``) is a task's binding to the interactive terminal
(plan R3 6.4).

The same code serves the Codex TUI in the relay (Codex sandbox) and, from Phase 2, the
interactive Claude process in the launcher. Each child's environment carries a marker, so its
tree can be found and ended. The Codex TUI's holds no ORBITAL credential; the Claude
process's is R1a's pinned launch environment, with the process's own exec token (plan R3 6.2).
"""
