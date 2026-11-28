# R1 Relocation Report — `orbital_core.bridges`

> Project `ORBITAL` — Requirement 1. Record of the bridge's relocation to `orbital_core/`, and of its verification before any further planning.

**Status:** complete. After the relocation, every function of the bridge was verified and no defect was found. Every document was checked. `specs/R1.md` is unchanged, as you instructed; §3 maps its text to the code.

| Item | Value |
|---|---|
| Date | 2026-11-28 |
| Branch | `dev/advance`: local commits, not pushed |
| Code under test | `orbital_core/` at `37c2de7`, tree `9de849b901de`. The later commits change documents only. |
| Governing document | `CONSTRICTION.md`, Project layout. It takes precedence over `specs/R1.md`. |
| Your decisions | Layout: option C, renaming the import package to `orbital_core`. Older documents: notes only. Live verification: at most 5 real Claude Code runs. |
| Prepared by | Claude Code (Claude Opus 5.5) |
| Evidence paths | Relative to `.tmp/relocation-verify/`, which is temporary: never committed, never deleted |

## Contents

1. [Summary](#1-summary)
2. [The relocation](#2-the-relocation)
3. [`specs/R1.md`, left unchanged](#3-specsr1md-left-unchanged)
4. [Documents](#4-documents)
5. [Verification](#5-verification)
6. [Findings](#6-findings)
7. [Still pending](#7-still-pending)

## 1. Summary

- **The change.** The Python host code moved from `src/orbital/` to `orbital_core/`, as `CONSTRICTION.md` requires, and the import package was renamed from `orbital` to `orbital_core`. The bridge is now `orbital_core.bridges`.
- **Only the package name changed.** That is 116 lines in 46 modules: 107 imports, 5 docstring mentions and 4 logger names.
  - Unchanged: the wire protocol, the signatures, the CLI commands, options and exit codes, the `ORBITAL_BRIDGE_*` variables, the results and the behaviour.
  - The distribution is still called `orbital`, and the command is still `orbital-bridge`.
- **Verification (§5):**
  - Python: a new temporary suite of 346 tests covers every component.
    - Every test passes on Python 3.14. On 3.11 and 3.12, 345 pass and 1 is skipped by design.
    - `ruff`, `ruff format` and strict `mypy` are clean.
  - Live: 5 real Claude Code runs (2.1.332) reproduce D-4, D-5, D-7, D-8 and D-9, and all 12 checks pass.
  - Not run: no macOS monitor exists yet, so no monitor build or test and no host–monitor integration check ran. The dual-sandbox re-test remains yours.
- **Documents (§4).**
  - `README.md`, `docs/bridges.md` and `plans/R1.md` §14 B describe the relocated package, and their commands run as written.
  - `plans/R1.md`, `plans/R1-fix.md` and `qas/R1.md` keep their history and carry a dated relocation note.
  - `specs/R1.md` is unchanged.
- **No defect was found in `orbital_core`.**

## 2. The relocation

| Aspect | Before | After |
|---|---|---|
| Location | `src/orbital/` | `orbital_core/` |
| Import package | `orbital` (`orbital.bridges`) | `orbital_core` (`orbital_core.bridges`) |
| Public API | 11 names from `orbital.bridges` | the same 11 names from `orbital_core.bridges` |
| Running without installing | `PYTHONPATH=<repo>/src python3 -m orbital.bridges` | `PYTHONPATH=<repo> python3 -m orbital_core.bridges` |
| Console script | `orbital-bridge`, `orbital.bridges.cli.main:main` | `orbital-bridge`, `orbital_core.bridges.cli.main:main` |
| Logger names | `orbital.bridges.cli`, `.server`, `.executor` | `orbital_core.bridges.cli`, `.server`, `.executor` |
| Distribution | `orbital` 0.1.0 | unchanged |
| Package discovery | `where = ["src"]` | `where = ["."]`, `include = ["orbital_core", "orbital_core.*"]`, `namespaces = false` |
| ruff `src`; mypy `files` | `src`; `src` | `.`; `orbital_core` |

**Decision.** `CONSTRICTION.md` requires the Python host code in `orbital_core/`, with no wrapper directory. `specs/R1.md` names the import path `orbital.bridges`. Of the three layouts offered, you chose option C on 2026-11-28: rename the import package to `orbital_core`.

**What changed in the code.** The only substitution was `orbital.bridges` → `orbital_core.bridges`.

- It touched 116 lines in 29 modules; the other 17 modules are byte-identical.
- Applying the reverse substitution to every new file reproduces the original byte for byte, and the file modes are kept.
- Log lines now carry the new logger names. Their message texts are unchanged, so the expected log lines in `plans/R1.md` §16 still apply.

**Commits.** `CONSTRICTION.md` asks for one file and one operation per commit, with documents committed separately:

| Commits | Change |
|---|---|
| 46 `add:` commits, from `5751e54` | each module at its new path |
| `d906f70` | `pyproject.toml` builds `orbital_core` from the project root |
| 46 `remove:` commits, ending at `5c8500c` | each old file under `src/` |
| `4eb4d5c`, `e3b589a`, `b424375` | `README.md`, `docs/bridges.md`, `plans/R1.md` (§14 B and revision 7) |
| `86c5d9d`, `30cfc0e`, `37c2de7` | the development environment: dev dependency group, Swift and Xcode entries in `.gitignore`, README Development section |

`git log --follow` does not cross the move. Each `add:` message names the module's old path and its last commit there.

## 3. `specs/R1.md`, left unchanged

As you instructed, `specs/R1.md` keeps its text. `CONSTRICTION.md` takes precedence over it, and your choice of option C settles the difference. This is how its text maps to the code:

| Requirement text | Now met by |
|---|---|
| Objective 1: "a `Python` package named `orbital`" | The distribution package is still named `orbital`. Its import package is `orbital_core`. |
| Objectives 2, 3 and 5: what `orbital` must and must not do | The same package: the distribution `orbital`, with its code in `orbital_core`. |
| Objective 7: implemented "within the subpackage `orbital.bridges`" | `orbital_core.bridges`, with the same modules |
| Objectives 8–12: what `orbital.bridges` must do | `orbital_core.bridges`, unchanged in behaviour (§5) |
| AC1: a client submits a prompt "through `orbital.bridges`" | through `orbital_core.bridges` |
| AC7: all bridge functionality "accessible through the `orbital.bridges` subpackage" | the same 11 public names, from `orbital_core.bridges` |

Wherever `specs/R1.md` says `orbital.bridges`, read `orbital_core.bridges`. Nothing else in the specification depends on the package name.

## 4. Documents

Every tracked document was audited after the relocation with `doc_audit.py`. It looks for paths through `src/`, the module `orbital.bridges`, the package name `orbital`, the old logger names and the old `.env` environment.

| Document | Finding | Action |
|---|---|---|
| `README.md` | It describes `orbital_core.bridges`, and its commands run as written. | updated, `4eb4d5c` |
| `docs/bridges.md` | It describes `orbital_core.bridges`, and one sentence names the former package on purpose. Its tables match the code, and its commands run as written. | updated, `e3b589a` |
| `plans/R1.md` | §14 B, the setup your re-test uses, runs as written. The rest is the plan's history, and a relocation note at the top maps the old names. | updated, `b424375` (revision 7) |
| `plans/R1-fix.md` | A record of the fix round, made at `src/`. | relocation note added; no other text changed (your decision) |
| `qas/R1.md` | A record of the QA pass at `eef7a7b`, including log excerpts. | relocation note added, which also maps the logger names; no other text changed |
| `specs/R1.md` | It names `orbital` and `orbital.bridges`. | unchanged, as you instructed; mapped in §3 |
| `specs/R1a.md` | Its 4 `src/` paths are inside GitHub permalinks pinned to `e005938`, and those stay valid. | unchanged |
| `specs/R2.md`, `R3.md`, `R4.md` | No relocation-relevant reference. | unchanged |
| `CONSTRICTION.md` | It names `src/` only as a forbidden wrapper. | unchanged |
| Code and `pyproject.toml` | No old path or name. | — |

The tests also compared these tables in `docs/bridges.md` and `README.md` with the code: statuses, error codes, exit codes, the server and client variables, the limits, the CLI options and the Python API (§5.1).

## 5. Verification

### 5.1 Python: temporary suite, run on the code of `37c2de7`

- **Gates:** `ruff check orbital_core`, `ruff format --check orbital_core` and `mypy` (strict, 46 files) are all clean.
- **Suite:** `tests/` holds 346 tests and uses only the fake `fakes/fake_claude.py`. The fake emulates the result shapes that R1's Phase F observed, and Claude Code's refusal of a session id already used in the same directory.

| Interpreter | Result | Evidence |
|---|---|---|
| Python 3.14.10, `.venv` (editable install) | 346 passed in 68.7 s | `runs/20261128T152431-py314-e554`, `results/junit-py314-run2.xml` |
| Python 3.11.18, no install | 345 passed, 1 skipped, in 52.0 s | `runs/20261128T152551-py311-36cf`, `results/junit-py311-run1.xml` |
| Python 3.12.16, no install | 345 passed, 1 skipped, in 52.2 s | `runs/20261128T152643-py312-ade3`, `results/junit-py312-run1.xml` |

The skipped test needs the console script of an editable install. On every interpreter, the wheel test installs and runs the console script instead.

| Component | Tests | What is exercised |
|---|---|---|
| Models and shared helpers | 65 | <ul><li>The six statuses and their claims.</li><li>Each of the 23 error codes against its documented status.</li><li>Strict parsing and the invariants of requests, results and errors.</li><li>Strict JSON: duplicate keys, NaN, deep nesting, invalid UTF-8.</li><li>Lone surrogates.</li></ul> |
| Authentication | 18 | <ul><li>Key parsing, and the key's redaction.</li><li>The replay cache: replay, expiry, capacity.</li><li>The canonical strings.</li><li>Every 401 reason, in the documented order.</li><li>The nonce is recorded only after the signature verifies.</li><li>A response is bound to the method, target, nonce, status and body.</li></ul> |
| Executor helpers and server settings | 68 | <ul><li>argv, with the fixed flags last.</li><li>Removal of `ORBITAL_BRIDGE_*` and the 13 session variables.</li><li>Every branch of the success rule.</li><li>The `claude_args` deny-list.</li><li>Every `ORBITAL_BRIDGE_*` server variable.</li></ul> |
| Process supervision and the executor | 21 | <ul><li>stdin delivered byte for byte.</li><li>Bounded capture.</li><li>On the deadline, SIGTERM, then SIGKILL after the grace period.</li><li>Descendants in other sessions.</li><li>Cancellation.</li><li>Held pipes.</li><li>An unexpected error never leaves the child running.</li><li>`--version`.</li><li>A reused session id.</li></ul> |
| The server over HTTP | 47 | <ul><li>Framing: 411, 400, 413 and truncated bodies.</li><li>Each authentication failure on the wire, without the executor ever being invoked.</li><li>Routing, and 405 with `Allow`.</li><li>Invalid submissions.</li><li>Idempotent resubmission, conflicts, one task at a time, retention, shutdown, internal errors.</li><li>Absolute-form targets, IPv6, the response headers.</li><li>Logs that never contain prompts, responses or the key.</li></ul> |
| The client | 92 | <ul><li>Settings and URL rules.</li><li>Mapping of verified replies.</li><li>Unverified 401, 403, 5xx and redirects are never trusted.</li><li>Connection failure, interruption, timeout, oversized replies.</li><li>Retries after 1, 2, 4, 8 and 16 s.</li><li>The wait budget and `wait_deadline_reached`.</li><li>A forward proxy, `NO_PROXY` and `--no-proxy`.</li><li>The API end to end.</li></ul> |
| The command line | 17 | <ul><li>Help.</li><li>Every usage error exits 2 and sends nothing.</li><li>Every exit code from 0 to 6, against a live server.</li><li>stdin and `--prompt-file`.</li><li>The `serve` startup checks.</li><li>`--claude-arg` and `ORBITAL_BRIDGE_CLAUDE_ARGS`.</li><li>Stops on SIGINT, SIGTERM and SIGHUP reap the task.</li><li>`nohup`.</li><li>A second signal during a stop.</li><li>The documented orphan after SIGKILL.</li><li>Restart semantics.</li><li>The console script.</li></ul> |
| Static audit, documents, packaging | 17 | <ul><li>Standard library only.</li><li>No Docker, `sbx`, Unix-socket or OpenAI code.</li><li>Network access and subprocesses confined to their components.</li><li>Helpers in `utils` modules.</li><li>No old name anywhere.</li><li>The documents' tables checked against the code.</li><li>The README and docs commands run as written.</li><li>The wheel (46 modules and the entry point), installed outside the repository and used.</li></ul> |
| Hygiene | 1 | Nothing the suite started is left running. |

### 5.2 Live Claude Code: `live/run-20261128T202931Z`

You authorized at most 5 runs for this verification; 5 were used and none was repeated.

- **Setup:** Claude Code 2.1.332, Python 3.14.10 and the code of `37c2de7`, in one sandbox on 127.0.0.1.
- **How the bridge ran:** the way the sandboxes run it, as `python3 -m orbital_core.bridges` without installing.
- **Prompts:** the prompts of `plans/R1.md` §16, unchanged.

| Check | Procedure step | Result |
|---|---|---|
| P-1 | signed ping | `{"ok": true}`, exit 0 |
| L1 | D-4 | `succeeded` with `ORBITAL-OK`, exit 0. `serve.log` shows the id accepted and finished. |
| L2 | D-5 | `succeeded`. The workdir holds `orbital-acceptance.txt`, containing `ORBITAL-R1`. |
| L3 | D-7, with `--execution-timeout 10` | `timed_out` / `execution_timeout`, exit 3. Right after: no bridge-started run and no `sleep 60` remained, and the transcript has no `SLEPT`. |
| L4 | D-8, with an invalid model | `failed` / `claude_error`, exit 1, with `terminal_reason=api_error` and `api_error_status=404` |
| L5 | D-9 | `running`, exit 6. The server was stopped with SIGINT while `sleep 60` ran. `serve.log` then shows `stopping (SIGINT)`, Claude Code exiting with status 143, `failed (execution_cancelled)` and `stopped`, in that order. Nothing remained, the transcript was last written at the stop, and it has no `SLEPT`. Afterwards the task read `communication_error` / `connection_failed` while the server was down, and `unknown_task` after a restart. |

Every server stopped gracefully, with exit 0. Each server start also ran `claude --version`, which sends no prompt.

### 5.3 Not run

- **macOS monitor builds or tests, and host–monitor integration checks:** `orbital_monitors/` does not exist yet.
- **The dual-sandbox procedure:** yours, as before (§7).
- **Codex:** the CLI is installed but not logged in. Nothing here used an OpenAI account.

## 6. Findings

**No defect was found in `orbital_core`.** The harness's first full run reported 33 failures, all of them in the harness: the fake Claude Code was not executable, and two tests contained errors. They were fixed before the recorded runs, and no source file changed.

Three behaviours are worth knowing. The relocation did not change any of them.

- **Held pipes.** After a normal exit, a process started by Claude Code that keeps the output pipes open is left running. The bridge returns after a 2 s grace period, uses the output captured so far and logs a warning.
- **Crash or SIGKILL.** A crash or SIGKILL of the server leaves the running Claude Code as an orphan. The documented `pgrep` check finds it.
- **Editable installs.** setuptools prints a generic notice that a same-named directory in the working directory takes precedence. Here both are the same `orbital_core/`.

## 7. Still pending

- **Your targeted dual-sandbox re-test:** A-1 (D-9), A-2 (D-7) and A-3 (D-2), using `plans/R1.md` §14 B as revised. The code under test is `orbital_core/` at the latest commit.
- **Fetching the commits:** they are local. Fetch them on the host with `git fetch sandbox-orbital.lab`.
- **`specs/R1.md`:** it still says `orbital.bridges`, as you instructed (§3).
