"""ORBITAL: bridges between AI agents.

R1 provides :mod:`orbital_core.bridges`: a ChatGPT agent, Codex, delegates a task to Claude Code
running in a separate sandbox and retrieves the result over the network. R1a gives that
delegation one engagement: one bound Codex thread and one selected Claude Code conversation in
which its tasks continue; a fresh conversation, or a return to a retained one, happens only on
the operator's signed decision. Its components are the host service (:mod:`orbital_core.host`),
the launcher that runs Claude Code (:mod:`orbital_core.launcher`), the Codex relay
(:mod:`orbital_core.codex`), the worker side's executor (``orbital-bridge serve``) and the
operator's command line (:mod:`orbital_core.control`). R2 lets the two agents work through that
delegation: Claude Code reports its progress, asks questions and hands off its evidence through
a helper (``orbital-report``), and Codex follows the task's events and answers
(``orbital-bridge events``, ``reply`` and ``receipt``), each guided by its skill
(``orbital-coordinator``, ``orbital-worker``).
"""
