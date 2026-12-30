<p align="center">
  <img src="./assets/logo.png" alt="ORBITAL logo" width="200">
</p>

<h1 align="center">ORBITAL</h1>

<p align="center">
  <strong>An extensible orchestration system for collaborative AI-assisted software development.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/status-design%20phase-blue" alt="Status: design phase">
  <img src="https://img.shields.io/badge/master-Rust-orange" alt="Master: Rust">
  <img src="https://img.shields.io/badge/agent-Python-3776AB" alt="Agent: Python">
  <img src="https://img.shields.io/badge/isolation-Docker%20Sandbox-2496ED" alt="Isolation: Docker Sandbox">
  <img src="https://img.shields.io/badge/license-MIT-green" alt="License: MIT">
</p>

> [!IMPORTANT]
> **Design phase.** The previous prototype is archived. This README describes the planned redesign. No build of the redesigned system is available on `main` yet.

[Architecture](#architecture) · [Repository isolation](#repository-isolation) · [Collaboration](#collaboration) · [Session recovery](#session-recovery) · [Development status](#development-status) · [Governance](#governance)

## Overview

**ORBITAL** is designed to let AI coding agents work on the same project in separate Docker Sandboxes. A human operator coordinates the work through a command-line interface on the host.

Suppose Claude Code asks Codex to fix a parser bug. While Codex works in its own clone, Claude Code could send a second failing input to the same Codex session and ask for an update. The roles could reverse on the next assignment.

## Architecture

| Component | Location | Planned responsibilities |
| --- | --- | --- |
| `orbital-master` | Host · Rust | Manage sandboxes and repository clones, route messages, track sessions and token usage, and host plugins |
| `orbital-agent` | Each sandbox · Python | Connect to the master, relay instructions and reports, monitor the connection, and retry after interruptions |
| `orbital-skills` | Each coding agent | Define how the agent delegates tasks, reports progress, requests updates, and carries out its assigned role |

```mermaid
flowchart TD
    subgraph Host["Host"]
        Master["orbital-master"]
        Master <--> Plugins["Plugins"]
    end

    subgraph A["Docker Sandbox A"]
        ClientA["orbital-agent"] <--> Codex["Codex"]
        SkillsA["orbital-skills"] -.-> Codex
        Codex <--> CloneA["Local clone A"]
    end

    subgraph B["Docker Sandbox B"]
        ClientB["orbital-agent"] <--> Claude["Claude Code"]
        SkillsB["orbital-skills"] -.-> Claude
        Claude <--> CloneB["Local clone B"]
    end

    Operator["Human operator"] <-->|CLI| Master
    Master <--> ClientA
    Master <--> ClientB
```

Solid arrows show communication or repository access. Dotted arrows show which skills guide each coding agent.

The Python client, `orbital-agent`, relays messages between the coding agent and `orbital-master`. All ORBITAL coordination between sandboxes goes through the master. Clients have no direct channel to one another.

The initial integration targets are OpenAI Codex, Anthropic Claude Code, and Google Antigravity. The diagram shows two of them to illustrate a single assignment.

### Host and sandbox lifecycle

The initial operator interface is CLI-only.

The master will create, start, manage, stop, and remove each sandbox independently. It will also maintain the association between each assignment, its sandbox, and its designated coding agent session.

### Repository isolation

Each sandbox will have its own working tree and local Git history. Its clone will use the host repository as its remote.

The design aims to limit access to unrelated branches and history, keep the owner's GitHub credentials outside the sandboxes, and preserve human control over integration and publication.

```mermaid
flowchart TD
    A["Sandbox clone A"] -->|Fetch from origin| Host["Host repository"]
    B["Sandbox clone B"] -->|Fetch from origin| Host
    Host -->|Owner publishes| GitHub["GitHub repository"]
```

Each sandbox clone initiates its own fetch from the host.

The owner controls which changes enter the host repository and which reach GitHub.

## Collaboration

The **supervisor** delegates work and follows its progress. The **executor** carries out the task and reports the result.

These roles depend on the assignment and can be filled by agents from any supported provider. `orbital-skills` describes each role's behavior. Neither role requires a dedicated service.

The executor reports progress throughout the assignment. The supervisor also requests updates, taking the frequency of recent reports into account.

```mermaid
sequenceDiagram
    participant S as Supervisor
    participant A as orbital-agent A
    participant M as orbital-master
    participant B as orbital-agent B
    participant E as Executor

    S->>A: Delegate task
    A->>M: Forward task
    M->>B: Route task
    B->>E: Deliver instructions

    loop During the assignment
        opt Supervisor requests an update
            S->>A: Ask for status
            A->>M: Forward request
            M->>B: Route request
            B->>E: Request progress
        end
        E->>B: Report progress
        B->>M: Forward report
        M->>A: Route report
        A->>S: Deliver update
    end

    E->>B: Report completion
    B->>M: Forward result
    M->>A: Route result
    A->>S: Deliver result
```

### Session continuity

Follow-up instructions should reach the designated session whenever it remains available.

After an interruption, the master should recover the existing session association.

Creating a managed session or switching to another one requires explicit authorization for the affected assignment.

### Session recovery

If `orbital-agent` loses contact with `orbital-master`, it warns the coding agent that the development configuration is unsecured and instructs it to pause affected work.

The coding agent preserves its session, development context, working tree, Git index, and uncommitted changes.

The local client continues monitoring the connection and periodically retries.

```mermaid
stateDiagram-v2
    [*] --> Working
    Working --> Paused: Connection lost
    Paused --> Paused: Retry fails
    Paused --> AwaitingInstructions: Connection restored
    AwaitingInstructions --> Paused: Connection lost
    AwaitingInstructions --> Working: Authorized to resume
```

**Resuming work requires both restored coordination and explicit instructions authorizing continuation.**

## Token usage and plugins

The master will record and display the token usage each coding agent or provider makes available.

The initial scope excludes estimating remaining quotas, predicting provider limits, automatically suspending work when a quota is expected to run out, and automatically resuming sessions when a quota resets.

The native plugin system is part of the initial design.

Possible extensions include workflow checks, additional progress monitoring, resource policies, and external integrations.

## Development status

| Area | Status |
| --- | --- |
| Previous prototype | Archived |
| Redesigned architecture | Design phase |
| Initial specification | `ORB-S-1-R-1` is the planned identifier |
| Master, sandbox client, skills, and plugins | Planned |
| Provider integrations | Planned |

The archived [Python bridge prototype](https://github.com/albus-xiao-03/orbital/tree/archive/prototype-1/feature/bridge) is available for historical reference.

## Governance

ORBITAL uses [DreamData](https://github.com/albus-xiao-03/dreamdata) annotated Markdown (`.ddoc.md`) for its governance drafts.

These documents describe how contributors would develop and verify ORBITAL itself.

| Document | Scope | Approval | Progress |
| --- | --- | --- | --- |
| [ORB-G-0-R-1](./docs/governances/ORB-G-0-R-1.ddoc.md) | Project authority, delegation, decisions, traceability, and change control | `unreviewed` | `drafted` |
| [ORB-G-1-R-1](./docs/governances/ORB-G-1-R-1.ddoc.md) | Workspaces, repository access, implementation, testing, and artifact preservation | `unreviewed` | `drafted` |

**Neither draft is in force.**

The project framework takes effect when the owner records approval of that exact revision.

The development policy takes effect only once the framework is in force and the owner has separately approved the exact policy revision.

Under the proposed policy, coding agents developing ORBITAL could commit locally within their assignments and fetch from the verified, read-only host `origin`.

They would be prohibited from pushing to any remote or accessing the project's GitHub repository directly. The owner would handle integration and publication.

### DreamData baseline

The framework proposes DreamData `0.1.0-alpha` with document schema `1.0.0` and references two specific Hypotheses.

- [DD-H-0-R-1](https://github.com/albus-xiao-03/dreamdata/blob/main/hypothesis/DD-H-0-R-1.ddoc.md) defines universal document structure, syntax, identity, and preservation.
- [DD-H-1-R-1](https://github.com/albus-xiao-03/dreamdata/blob/main/hypothesis/DD-H-1-R-1.ddoc.md) defines document templates, obligations, and lifecycle requirements.

The two projects have separate development roadmaps.

Runtime integration with DreamData remains future work. One goal is to trace an assignment from its governing specification through implementation, review, and verification evidence.

## License

ORBITAL is distributed under the [MIT License](./LICENSE).

Copyright © 2026 albus.xiao