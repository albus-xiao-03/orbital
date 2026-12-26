<p align="center">
  <img src="./assets/logo.png" alt="ORBITAL Logo" width="200">
</p>

<h1 align="center">ORBITAL</h1>

<p align="center">
  <strong>An extensible orchestration system for collaborative AI-assisted software development.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/status-design%20phase-blue" alt="Status">
  <img src="https://img.shields.io/badge/master-Rust-orange" alt="Rust">
  <img src="https://img.shields.io/badge/agent-Python-3776AB" alt="Python">
  <img src="https://img.shields.io/badge/isolation-Docker%20Sandbox-2496ED" alt="Docker Sandbox">
  <img src="https://img.shields.io/badge/license-MIT-green" alt="License">
</p>

---

## Overview

**ORBITAL** is an orchestration system designed to coordinate multiple AI coding agents operating in independently isolated development environments.

It provides a centralized infrastructure for managing development environments, coordinating cross-agent collaboration, maintaining session continuity, isolating source repositories, and monitoring resource consumption.

ORBITAL allows coding agents from different providers to participate in the same development project, assume different responsibilities, and collaborate through a common communication architecture.

The project is designed around three fundamental principles.

- **Isolation** — Each coding agent operates within an independently managed development environment.
- **Coordination** — Collaboration between coding agents is mediated by a central authority.
- **Extensibility** — Additional capabilities and development workflows can be introduced through plugins and skills.

> [!IMPORTANT]
> ORBITAL is undergoing a complete architectural redesign.
> The previous prototype has been archived.
> This README describes the initial requirements of the redesigned system.
> The features described below are pending implementation.

## Architecture

ORBITAL consists of three primary components.

| Component | Language / Format | Responsibility |
| --- | --- | --- |
| `orbital-master` | Rust | Central orchestration, resource management, and infrastructure control |
| `orbital-agent` | Python | Sandbox-local communication and integration |
| `orbital-skills` | Agent-specific skills | Collaboration behaviors and development workflows |

```mermaid
flowchart TD
    User["Human Operator"]

    subgraph Host["Host Environment"]
        Master["orbital-master · Rust"]
        Plugins["Plugin System"]
        Repository["Host Repository"]
        Docker["Docker Sandbox Management"]

        Master <--> Plugins
        Master <--> Repository
        Master --> Docker
    end

    subgraph SandboxA["Docker Sandbox A"]
        AgentA["orbital-agent"]
        SkillsA["orbital-skills"]
        Codex["OpenAI Codex"]
        RepoA["Isolated Repository Clone"]

        Codex <--> SkillsA
        SkillsA <--> AgentA
        Codex <--> RepoA
    end

    subgraph SandboxB["Docker Sandbox B"]
        AgentB["orbital-agent"]
        SkillsB["orbital-skills"]
        Claude["Claude Code"]
        RepoB["Isolated Repository Clone"]

        Claude <--> SkillsB
        SkillsB <--> AgentB
        Claude <--> RepoB
    end

    subgraph SandboxC["Docker Sandbox C"]
        AgentC["orbital-agent"]
        SkillsC["orbital-skills"]
        Antigravity["Google Antigravity"]
        RepoC["Isolated Repository Clone"]

        Antigravity <--> SkillsC
        SkillsC <--> AgentC
        Antigravity <--> RepoC
    end

    User <-->|CLI| Master

    Master <--> AgentA
    Master <--> AgentB
    Master <--> AgentC

    Docker -.-> SandboxA
    Docker -.-> SandboxB
    Docker -.-> SandboxC
```

Each sandbox hosts its own coding agent, ORBITAL integration components, and repository clone.

All cross-sandbox collaboration within ORBITAL passes through `orbital-master`.

### `orbital-master`

`orbital-master` is a native Rust application running on the host machine.

It serves as the central authority responsible for managing the ORBITAL development infrastructure and coordinating collaboration between participating coding agents.

Its initial responsibilities include:

- Managing Docker Sandbox lifecycles.
- Establishing and maintaining connections with `orbital-agent` instances.
- Coordinating communication between coding agents.
- Managing isolated repository clones.
- Maintaining development session continuity.
- Monitoring token consumption.
- Providing a native plugin system.
- Exposing a command-line interface for human operation.

The initial implementation provides a CLI-only interface.

### `orbital-agent`

`orbital-agent` is a lightweight Python application deployed inside each participating Docker Sandbox.

It provides the communication interface between the sandbox-local coding agent and `orbital-master`.

Its responsibilities include:

- Establishing and maintaining communication with `orbital-master`.
- Forwarding collaboration requests and responses.
- Delivering instructions and development updates.
- Reporting relevant sandbox-local information.
- Monitoring the availability of `orbital-master`.
- Handling communication interruptions.

Each `orbital-agent` communicates exclusively with `orbital-master` for ORBITAL coordination.

Direct communication between separate `orbital-agent` instances is excluded from the architecture.

### `orbital-skills`

`orbital-skills` provides agent-specific instructions and capabilities that enable coding agents to participate in ORBITAL-managed development workflows.

Initial integration targets include:

| Coding Agent | Provider |
| --- | --- |
| Codex | OpenAI |
| Claude Code | Anthropic |
| Antigravity | Google |

The skills define how participating coding agents interact with ORBITAL, communicate with other participants, report development progress, and fulfill their assigned responsibilities.

Development roles are independent of the underlying coding agent provider.

For example, Claude Code may supervise an implementation performed by Codex, while Codex may supervise a separate implementation performed by Claude Code.

Neither role requires a dedicated supervisor or executor service.

## Initial Features

The following capabilities form the initial requirements of ORBITAL under `ORB-S-1-R-1`.

### Docker Sandbox Lifecycle Management

ORBITAL provides native management of Docker Sandbox environments through `orbital-master`.

The master is responsible for coordinating the creation, startup, operation, shutdown, and removal of managed sandboxes.

Each participating coding agent operates within its assigned sandbox, allowing development environments to be managed independently.

### Repository Clone Isolation

Each participating coding agent receives an isolated repository clone within its development environment.

```mermaid
flowchart TD
    GitHub["GitHub Repository"]
    Owner["Human Operator"]
    Host["Host Repository"]

    GitHub <--> Owner
    Owner <--> Host

    Host <--> CloneA["Sandbox A · Local Clone"]
    Host <--> CloneB["Sandbox B · Local Clone"]
    Host <--> CloneC["Sandbox C · Local Clone"]

    CloneA <--> AgentA["Coding Agent A"]
    CloneB <--> AgentB["Coding Agent B"]
    CloneC <--> AgentC["Coding Agent C"]
```

The host repository serves as the local remote for sandbox-managed repository clones.

The isolation model is designed to:

- Prevent concurrent development activities from interfering with one another.
- Preserve independent working trees and development contexts.
- Limit access to unrelated branches and development histories.
- Keep the owner's GitHub credentials outside coding agent environments.
- Preserve human authority over publication to GitHub.

Repository isolation is a native responsibility of `orbital-master`.

### Cross-Agent Collaboration

ORBITAL enables coding agents operating in separate sandboxes to collaborate through a centralized communication infrastructure.

Participating agents may assume different development roles according to the requirements of a particular assignment.

Initial collaboration capabilities include:

- Task delegation.
- Development progress reporting.
- Progress inquiries.
- Instruction delivery.
- Response exchange.
- Task completion reporting.

A typical collaboration workflow may resemble the following.

```mermaid
sequenceDiagram
    participant S as Supervisor
    participant A as orbital-agent A
    participant M as orbital-master
    participant B as orbital-agent B
    participant E as Executor

    S->>A: Delegate development task
    A->>M: Forward task
    M->>B: Deliver task
    B->>E: Provide instructions

    loop During development
        E->>B: Report progress
        B->>M: Forward progress
        M->>A: Deliver progress
        A->>S: Provide update

        opt Additional progress inquiry
            S->>A: Request update
            A->>M: Forward inquiry
            M->>B: Deliver inquiry
            B->>E: Request current status
        end
    end

    E->>B: Report completion
    B->>M: Forward completion
    M->>A: Deliver result
    A->>S: Provide result
```

The supervisor and executor are logical development roles implemented through `orbital-skills`.

The underlying communication infrastructure remains independent of these roles.

### Active Progress Reporting

ORBITAL supports bidirectional development progress monitoring.

An executing coding agent is expected to actively report its development progress throughout an assignment.

A supervising coding agent is also expected to actively request progress updates, taking the executor's reporting frequency into consideration.

These behaviors are defined through `orbital-skills`.

The initial `orbital-master` provides the infrastructure required to exchange these messages. Additional workflow enforcement may be introduced through plugins.

### Session Continuity

ORBITAL preserves the association between development assignments and their corresponding coding agent sessions.

Where an existing session is available, subsequent interactions should continue within the designated session to preserve development context and conversation history.

Session continuity includes:

- Maintaining associations between assignments and coding agent sessions.
- Reusing designated sessions across multiple interactions.
- Preserving development context throughout an assignment.
- Requiring explicit authorization for session creation and switching.
- Supporting the recovery of existing session associations following interruptions.

Session continuity remains independent of the development role assigned to a coding agent.

### Connection Loss and Recovery

Each `orbital-agent` regularly verifies its connection to `orbital-master`.

If the connection is lost, the affected `orbital-agent` must inform its associated coding agent that the current development configuration is unsecured and instruct it to temporarily pause development activities.

The `orbital-agent` continues attempting to reconnect to `orbital-master`.

```mermaid
stateDiagram-v2
    [*] --> Connecting
    Connecting --> Connected: Connection established
    Connected --> Disconnected: Connection lost
    Disconnected --> Paused: Notify coding agent
    Paused --> Paused: Retry connection
    Paused --> AwaitingInstructions: Connection restored
    AwaitingInstructions --> Connected: Authorized to resume
    AwaitingInstructions --> Paused: Connection lost
```

Restoring the connection does not automatically authorize the coding agent to resume development.

Further instructions are required before the affected development activities may continue.

### Token Usage Monitoring

`orbital-master` provides native monitoring of token consumption associated with participating coding agents.

The initial implementation focuses on recording and presenting consumed token usage, subject to the information available from each coding agent and its provider.

The initial requirements do not include:

- Remaining subscription quota estimation.
- Provider-specific quota prediction.
- Automatic workload suspension based on predicted quota exhaustion.
- Automatic session resumption following quota recovery.

These capabilities may be considered in subsequent development.

### Plugin System

ORBITAL provides a native plugin system through `orbital-master`.

The plugin architecture allows additional capabilities to be introduced while preserving the responsibilities of the core orchestration infrastructure.

Potential areas of extension include:

- Development workflow enforcement.
- Advanced progress monitoring.
- Additional resource management policies.
- External service integrations.
- Custom development automation.

The plugin system is part of the initial architecture. Individual extensions may be developed independently according to project requirements.

## Architectural Boundaries

ORBITAL separates infrastructure management, sandbox-local communication, and coding agent behavior into distinct responsibilities.

| Responsibility | Component |
| --- | --- |
| Docker Sandbox lifecycle management | `orbital-master` |
| Repository clone management | `orbital-master` |
| Cross-sandbox message coordination | `orbital-master` |
| Session continuity management | `orbital-master` |
| Token usage monitoring | `orbital-master` |
| Plugin management | `orbital-master` |
| Sandbox-local communication | `orbital-agent` |
| Connection monitoring and reconnection | `orbital-agent` |
| Coding agent integration | `orbital-skills` |
| Development role behavior | `orbital-skills` |
| Progress reporting and inquiries | `orbital-skills` |
| Extended workflow policies | Plugins |
| GitHub publication authority | Human operator |

This separation allows the underlying infrastructure, coding agent integrations, and development workflows to evolve independently.

## Development Status

ORBITAL is currently in the architectural design phase.

The initial specification is identified as `ORB-S-1-R-1`.

| Capability | Status |
| --- | --- |
| Native Rust master application | Planned |
| Command-line interface | Planned |
| Docker Sandbox lifecycle management | Planned |
| Python sandbox agent | Planned |
| Repository clone isolation | Planned |
| Cross-agent communication | Planned |
| Dynamic development roles | Planned |
| Agent-specific skills | Planned |
| Active progress reporting | Planned |
| Session continuity | Planned |
| Connection loss and recovery | Planned |
| Token usage monitoring | Planned |
| Native plugin system | Planned |

Installation instructions, configuration references, and operational documentation will be provided as implementation progresses.

## Development Guidelines

Development activities are subject to the applicable project constraints documented in [CONSTRICTION.md](./CONSTRICTION.md).

## License

ORBITAL is distributed under the [MIT License](./LICENSE).

Copyright © 2026 albus.xiao