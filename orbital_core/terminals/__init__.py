"""Terminals: a CLI in a PTY, its output, and its window size (plan R3 6.1, R3-02).

``PtySession`` starts a program with a PTY as its controlling terminal, so Ctrl-C and
``SIGWINCH`` behave as in a real terminal; the relay's Codex TUI starts through the
trampoline (``python3 -m orbital_core.terminals.trampoline``). A reader thread appends what
the program writes to an ``OutputRing``: absolute offsets, bounded, 4 MiB by default, so a
client reads from its own offset and learns when that offset has expired.

The same code serves the Codex TUI in the relay (Codex sandbox) and, from Phase 2, the
interactive Claude process in the launcher. Each child's environment holds no ORBITAL
credential and carries a marker, so its tree can be found and ended.
"""
