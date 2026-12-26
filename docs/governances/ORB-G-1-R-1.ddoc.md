<!-- dreamdata:archive
format: dreamdata
schema: "1.0.0"
archive: ORB-G-1-R-1
meanings:
  Project: ORBITAL
  TopClass: Governance document
  TopClassVersion: 1
  SecondClass: Revision
  SecondClassVersion: 1
title: "ORBITAL development governance"
purpose: "Govern development assignments, repository access, commit history, implementation, tooling, verification and temporary files."
owner: "Albus Xiao"
created_at: "2026-12-26T23:17:41Z"
related_files:
  - relation: follows
    archive: DD-H-0-R-1
  - relation: follows
    archive: DD-H-1-R-1
  - relation: follows
    archive: ORB-G-0-R-1
  - relation: references
    archive: "ORB-G-0-R-1#AUT-Auth-1"
  - relation: references
    archive: "ORB-G-0-R-1#AUT-Auth-2"
-->

<!-- dreamdata:status:begin
-->

<!-- dreamdata:approval:begin
-->

<!-- dreamdata:status
sequence: 1
state: unreviewed
changed_at: "2026-12-26T23:17:41Z"
actor:
  type: agent
  id: "ORB:Codex:governance"
  name: Codex
  session_id: null
ground: "The owner requested a replacement policy. No approval review has been requested for this exact version."
related_files: null
-->

<!-- dreamdata:approval:end
-->

<!-- dreamdata:progress:begin
-->

<!-- dreamdata:status
sequence: 1
state: drafted
changed_at: "2026-12-26T23:17:41Z"
actor:
  type: agent
  id: "ORB:Codex:governance"
  name: Codex
  session_id: null
ground: "The development policy has been drafted. Formal governance review and issuance remain outstanding."
related_files: null
-->

<!-- dreamdata:progress:end
-->

<!-- dreamdata:status:end
-->

<!-- dreamdata:table
contexts:
  AUT: "Authority over ORBITAL development"
  SBX: "Sandbox lifecycle and isolation"
  SES: "Session continuity and recovery"
  REP: "Repository access and integration"
  HIS: "Local commit history"
  MOD: "Component boundaries and shared interfaces"
  ENV: "Language environments and dependencies"
  TST: "Verification and test independence"
  TMP: "Temporary files and generated outputs"
entries:
  Auth: {meaning: Authority, role: authority}
  Rule: {meaning: Rule, role: rule}
  Check: {meaning: Compliance, role: compliance}
nodes:
  - {code: DOC, type: document, parent: null, title: "ORBITAL development governance"}
  - {code: SEC-1, type: section, parent: DOC, role: mandate, title: "Mandate"}
  - {code: AUT-Auth-1, type: entry, parent: SEC-1, context: AUT, entry: Auth, number: 1, title: "Project owner"}
  - {code: AUT-Auth-2, type: entry, parent: SEC-1, context: AUT, entry: Auth, number: 2, title: "Assigned participants"}
  - {code: SEC-2, type: section, parent: DOC, role: rule_group, title: "Sandbox and repository access"}
  - {code: SBX-Rule-1, type: entry, parent: SEC-2, context: SBX, entry: Rule, number: 1, title: "Workspace isolation"}
  - {code: SES-Rule-1, type: entry, parent: SEC-2, context: SES, entry: Rule, number: 1, title: "Managed sessions"}
  - {code: REP-Rule-1, type: entry, parent: SEC-2, context: REP, entry: Rule, number: 1, title: "Remote identity"}
  - {code: REP-Rule-2, type: entry, parent: SEC-2, context: REP, entry: Rule, number: 2, title: "Git configuration"}
  - {code: REP-Rule-3, type: entry, parent: SEC-2, context: REP, entry: Rule, number: 3, title: "Branch selection and reference"}
  - {code: REP-Rule-4, type: entry, parent: SEC-2, context: REP, entry: Rule, number: 4, title: "Working tree and synchronization"}
  - {code: REP-Rule-5, type: entry, parent: SEC-2, context: REP, entry: Rule, number: 5, title: "Restricted local operations"}
  - {code: SEC-3, type: section, parent: DOC, role: rule_group, title: "Local commit history"}
  - {code: HIS-Rule-1, type: entry, parent: SEC-3, context: HIS, entry: Rule, number: 1, title: "Commit boundaries"}
  - {code: HIS-Rule-2, type: entry, parent: SEC-3, context: HIS, entry: Rule, number: 2, title: "Review and attribution"}
  - {code: SEC-4, type: section, parent: DOC, role: rule_group, title: "Implementation and environments"}
  - {code: MOD-Rule-1, type: entry, parent: SEC-4, context: MOD, entry: Rule, number: 1, title: "Component boundaries"}
  - {code: ENV-Rule-1, type: entry, parent: SEC-4, context: ENV, entry: Rule, number: 1, title: "Rust"}
  - {code: ENV-Rule-2, type: entry, parent: SEC-4, context: ENV, entry: Rule, number: 2, title: "Python"}
  - {code: ENV-Rule-3, type: entry, parent: SEC-4, context: ENV, entry: Rule, number: 3, title: "Swift"}
  - {code: ENV-Rule-4, type: entry, parent: SEC-4, context: ENV, entry: Rule, number: 4, title: "Dependencies and tooling"}
  - {code: SEC-5, type: section, parent: DOC, role: rule_group, title: "Testing and temporary files"}
  - {code: TST-Rule-1, type: entry, parent: SEC-5, context: TST, entry: Rule, number: 1, title: "Development checks"}
  - {code: TST-Rule-2, type: entry, parent: SEC-5, context: TST, entry: Rule, number: 2, title: "Independent permanent harnesses"}
  - {code: TMP-Rule-1, type: entry, parent: SEC-5, context: TMP, entry: Rule, number: 1, title: "Scratch files and generated outputs"}
  - {code: SEC-6, type: section, parent: DOC, role: compliance, title: "Compliance"}
  - {code: SBX-Check-1, type: entry, parent: SEC-6, context: SBX, entry: Check, number: 1, title: "Assignment boundary"}
  - {code: SES-Check-1, type: entry, parent: SEC-6, context: SES, entry: Check, number: 1, title: "Session continuity"}
  - {code: REP-Check-1, type: entry, parent: SEC-6, context: REP, entry: Check, number: 1, title: "Remote and configuration integrity"}
  - {code: REP-Check-2, type: entry, parent: SEC-6, context: REP, entry: Check, number: 2, title: "Branch and work preservation"}
  - {code: REP-Check-3, type: entry, parent: SEC-6, context: REP, entry: Check, number: 3, title: "Restricted operations"}
  - {code: HIS-Check-1, type: entry, parent: SEC-6, context: HIS, entry: Check, number: 1, title: "Commit inspection"}
  - {code: MOD-Check-1, type: entry, parent: SEC-6, context: MOD, entry: Check, number: 1, title: "Interface consistency"}
  - {code: ENV-Check-1, type: entry, parent: SEC-6, context: ENV, entry: Check, number: 1, title: "Language environments"}
  - {code: ENV-Check-2, type: entry, parent: SEC-6, context: ENV, entry: Check, number: 2, title: "Dependency changes"}
  - {code: TST-Check-1, type: entry, parent: SEC-6, context: TST, entry: Check, number: 1, title: "Verification claims"}
  - {code: TST-Check-2, type: entry, parent: SEC-6, context: TST, entry: Check, number: 2, title: "Harness independence"}
  - {code: TMP-Check-1, type: entry, parent: SEC-6, context: TMP, entry: Check, number: 1, title: "Artifact retention"}
  - {code: SEC-7, type: section, parent: DOC, role: change_control, title: "Exceptions and change"}
-->

<!-- dreamdata:additional
annotations:
  legacy_repository: "albus-xiao-03/orbital"
  legacy_commit: "7f745e2e3fdc653fc627644c1eb35ad0572f7a46"
  legacy_path: "CONSTRICTION.md"
-->

<!-- dreamdata:begin
code: DOC
-->

# ORBITAL development governance

This policy defines how participants develop and verify
ORBITAL while preserving repository isolation, local work,
reproducible development environments and independent review.

<!-- dreamdata:begin
code: SEC-1
-->

## Mandate

Albus Xiao, owner of ORBITAL, is the issuing authority.

This document establishes the development governance of
ORBITAL under `ORB-G-0-R-1` and the adopted DreamData
Hypotheses.

Its jurisdiction covers the following activities.

- Development environment preparation.
- Repository access and local version control.
- Implementation and refactoring.
- Dependency management.
- Documentation development.
- Development testing.
- Permanent test harness development.
- Independent assessment and verification.
- Development session continuity and recovery.
- Temporary file and development artifact management.

It applies to contributors, coding agents, independent agent
sessions, subagents, reviewers and automation performing
assigned ORBITAL development activities.

The term **agent** identifies a participant performing an
assigned activity regardless of its provider, model, role
or execution environment.

The software component `orbital-agent` belongs to the
ORBITAL implementation and remains distinct from the coding
agent performing the development.

This revision takes effect when both of the following
conditions are satisfied.

1. `ORB-G-0-R-1` is effective.
2. The owner has explicitly approved this exact revision
   through its Approval history.

Upon taking effect, this revision replaces
`CONSTRICTION.md` in full.

The legacy file has no DreamData archive identity.
Its historical source is identified in the additional
metadata of this document.

A historical copy, obsolete repository reference or previous
agent instruction does not reinstate the legacy file.

Revocation or effective replacement ends reliance on this
revision.

A change to the superior governance framework follows its
applicable transition provisions.

<!-- dreamdata:begin
code: AUT-Auth-1
-->

### Project owner

`AUT-Auth-1` · Under `ORB-G-0-R-1#AUT-Auth-1`, Albus Xiao
holds final authority over ORBITAL development governance.

The owner retains authority over the following matters.

- Development assignments and their operational boundaries.
- Host repository management.
- Branch availability.
- Integration into the host repository.
- Publication to GitHub.
- Restricted repository operations.
- Development toolchain authorization.
- Restricted dependency changes.
- Permanent test harness assignments.
- Resolution of development governance conflicts.
- Issuance and revision of this policy.

The owner may authorize bounded development operations within
the applicable project governance framework.

The owner's authority under this document cannot displace
superior governance obligations.

<!-- dreamdata:end
code: AUT-Auth-1
-->

<!-- dreamdata:begin
code: AUT-Auth-2
-->

### Assigned participants

`AUT-Auth-2` · Under `ORB-G-0-R-1#AUT-Auth-2`, assigned
participants exercise the authority established by their
current assignments.

A developer performs authorized implementation activities,
maintains the assigned workspace and reports the resulting
changes and verification outcomes.

A reviewer examines available evidence within the assigned
review boundary and independently establishes findings.

A supervisor coordinates work and delegates responsibilities
within the applicable authority.

A participant MAY perform multiple roles when the assignment
permits them and applicable independence requirements remain
satisfied.

The permissions of a participant remain independent of the
capabilities of the software component being implemented.

An assignment to implement repository management, sandbox
management, communication, plugins or other infrastructure
does not independently authorize the participant to exercise
those capabilities against live infrastructure.

None of these assigned roles confers formal document approval
authority.

<!-- dreamdata:end
code: AUT-Auth-2
-->

<!-- dreamdata:end
code: SEC-1
-->

<!-- dreamdata:begin
code: SEC-2
-->

## Sandbox and repository access

<!-- dreamdata:begin
code: SBX-Rule-1
-->

### Workspace isolation

`SBX-Rule-1` · `AUT-Auth-2` · At assignment, handoff or
resumption, the responsible participant MUST establish the
current workspace, permitted operations, governing baseline
and applicable information boundaries.

A coding agent MUST perform ordinary ORBITAL development
within its assigned Docker Sandbox repository clone.

The assignment MAY identify a separate environment for an
authorized activity, including dedicated verification,
platform-specific development and device testing.

Such an assignment authorizes only the identified activities
within that environment.

The participant MUST preserve the isolation of independent
development environments.

The participant MUST NOT perform any of the following
operations under an ordinary development assignment.

- Modify Docker Sandbox settings.
- Modify host repository isolation mechanisms.
- Access another participant's development workspace.
- Import an excluded development context.
- Transfer work across an unauthorized information boundary.
- Use an available credential to expand its assigned authority.
- Treat implementation access as operational authorization.

A participant MUST NOT circumvent a restriction through
alternative commands, scripts, APIs, delegated operations,
plugins, skills or other mechanisms intended to achieve the
same prohibited effect.

When an operation conflicts with an applicable governance
requirement, the participant MUST preserve the existing work,
identify the affected operation and governing rule, suspend
that operation and report the conflict.

Independent authorized work MAY continue.

<!-- dreamdata:end
code: SBX-Rule-1
-->

<!-- dreamdata:begin
code: SES-Rule-1
-->

### Managed sessions

`SES-Rule-1` · `AUT-Auth-2` · When a development assignment
operates through ORBITAL-managed coordination, the coding
agent MUST use its designated session and authorized
communication channel through `orbital-master`.

The coding agent MUST preserve the association between its
assignment, development environment and designated session.

Creating or switching a managed session requires explicit
authorization covering the affected assignment.

When the managed coordination channel is lost, the affected
coding agent MUST perform the following actions.

1. Treat the current development configuration as unsecured.
2. Temporarily suspend affected development activities.
3. Preserve the current session and development context.
4. Preserve the working tree, index and uncommitted changes.
5. Await authorized continuation instructions.

Connection monitoring, interruption reporting and
reconnection activities MAY continue.

Restoration of the connection does not independently
authorize development resumption.

Resumption requires restored coordination and further
authorized instructions.

Manually supervised development remains permissible before
ORBITAL-managed coordination becomes available.

This rule does not establish a dependency on a completed
ORBITAL implementation for the development of ORBITAL itself.

<!-- dreamdata:end
code: SES-Rule-1
-->

<!-- dreamdata:begin
code: REP-Rule-1
-->

### Remote identity

`REP-Rule-1` · `AUT-Auth-2` · Before performing any remote
operation on the development clone, the coding agent MUST
verify the effective identity of the repository remote.

The current repository arrangement consists of three
distinct environments.

| Environment | Responsibility |
| --- | --- |
| GitHub repository | Owner-controlled remote preservation and publication |
| Host repository | Owner-controlled branch availability and integration |
| Sandbox repository | Authorized local development |

Under the owner-configured Docker Sandbox clone arrangement,
`clone.originFromSource` is enabled.

The expected fetch destination of `origin` is the read-only
host repository source at `/run/sandbox/source`.

The agent MAY use read-only inspection operations such as
`git remote get-url --all origin` to establish the effective
destination.

The agent MUST identify a missing, ambiguous or unexpected
remote destination before attempting remote communication.

An unexpected configuration MUST suspend the affected remote
operations until the configuration is corrected by the owner.

The agent MUST report the discrepancy without exposing
credentials or other sensitive configuration values.

The agent MAY perform the following operations against the
verified host `origin`.

- Inspect available branch references.
- Inspect applicable remote information.
- Fetch committed changes.
- Read authorized remote-tracking branches.
- Compare authorized local and host-derived history.

The agent MUST NOT perform any of the following operations
against the actual ORBITAL development repositories.

- Push to any repository destination.
- Write directly to the host repository.
- Modify host branches, references or working files.
- Access the project's GitHub repository directly.
- Obtain ORBITAL development history through another remote.
- Obtain or use the owner's GitHub credentials.
- Redirect repository operations through an alternative
  transport to bypass isolation.

The owner retains responsibility for host integration and
publication.

The availability of additional propagated remotes does not
grant authority to use them.

<!-- dreamdata:end
code: REP-Rule-1
-->

<!-- dreamdata:begin
code: REP-Rule-2
-->

### Git configuration

`REP-Rule-2` · `AUT-Auth-2` · When inspecting or operating
the development clone, the coding agent MAY read Git settings
necessary to establish the development configuration.

The agent MUST limit inspection to information relevant to
the assigned activity and avoid disclosing credentials.

The agent MUST NOT independently change any of the following.

- Repository-level Git configuration.
- User-level Git configuration.
- System-level Git configuration.
- Configured repository remotes.
- Fetch or push destinations.
- Authentication mechanisms.
- Credential helpers or credential storage.
- Active Git hooks or hook configuration.

Git MAY create local tracking metadata as part of an
authorized branch creation operation.

This permission is limited to the automatic tracking
configuration associated with that operation.

It does not extend to changing a remote destination,
authentication mechanism or unrelated Git setting.

An agent encountering an incorrect Git configuration MUST
report the affected setting and resulting limitation.

<!-- dreamdata:end
code: REP-Rule-2
-->

<!-- dreamdata:begin
code: REP-Rule-3
-->

### Branch selection and reference

`REP-Rule-3` · `AUT-Auth-2` · During the owner-managed
development period, the owner determines which branches are
available through the host repository.

Unless a narrower assignment or information boundary applies,
the coding agent MAY perform the following operations within
its sandbox repository without requesting separate permission.

- List available branches.
- Inspect branch-level information.
- Inspect directory structures on available branches.
- Inspect files and their contents on available branches.
- Inspect commit history.
- Compare branches and commits.
- Inspect file-level and in-file changes.
- Reference relevant implementations and documentation.
- Switch between available branches.
- Create sandbox-local tracking branches.
- Create sandbox-local development branches from an
  authorized starting point.

Permitted operations include appropriate uses of the
following commands.

| Command | Permitted purpose |
| --- | --- |
| `git branch` | Inspect branches and create authorized local branches |
| `git switch` | Change the active branch or create an authorized local branch |
| `git checkout` | Perform authorized branch selection |
| `git log` | Inspect accessible history |
| `git show` | Inspect accessible objects and historical content |
| `git diff` | Compare accessible development states |
| `git merge-base` | Establish applicable history relationships |

Explicit branch exclusions, pinned baselines, archived-work
restrictions and independent-review requirements remain
applicable.

Cached objects, stale remote-tracking references and known
commit addresses MUST NOT be used to retrieve excluded
development material.

The availability of a branch permits inspection within this
rule.

It does not independently authorize modification, integration
or publication of that branch.

Switching branches does not change the assignment or
reactivate historical requirements, superseded governance
or abandoned implementation decisions.

A more restrictive information boundary established for an
independent assignment MUST remain effective even when the
underlying repository technically exposes additional
information.

<!-- dreamdata:end
code: REP-Rule-3
-->

<!-- dreamdata:begin
code: REP-Rule-4
-->

### Working tree and synchronization

`REP-Rule-4` · `AUT-Auth-2` · Before switching branches,
updating a branch or committing changes, the coding agent
MUST inspect the current branch, index and working tree.

The agent MUST preserve unrelated work, including changes
created by the owner, another participant or another
development session.

The agent MUST avoid unintentionally carrying changes across
branches or assignments.

The agent MAY edit, stage and commit changes within an
authorized development assignment on the assigned branch
or a sandbox-local branch created for that assignment.

The agent MAY use `git fetch origin` to obtain committed
host updates for inspection.

When the assignment permits synchronization, the agent MAY
fast-forward the assigned branch from its matching verified
host branch.

An explicit operation such as
`git pull --ff-only origin <branch>` is permitted when the
destination and corresponding branch have been verified.

The agent MUST preserve any revision explicitly pinned by
the assignment.

The agent MUST stop the affected update and report the
condition when any of the following circumstances occurs.

- The histories have diverged.
- The update would displace a pinned baseline.
- The update would overwrite unrelated work.
- The source branch cannot be established.
- The operation would require unauthorized integration.
- The operation would violate an independent-review boundary.

The agent MUST NOT resolve such a condition by silently
discarding or rewriting existing work.

<!-- dreamdata:end
code: REP-Rule-4
-->

<!-- dreamdata:begin
code: REP-Rule-5
-->

### Restricted local operations

`REP-Rule-5` · `AUT-Auth-1` · Before a developer performs a
restricted operation against the development repository,
the owner MUST explicitly authorize the operation, target
and applicable scope.

The following operations require that authorization.

- `git reset` in any mode.
- Forced checkout or branch switching.
- Destructive working-tree cleanup.
- Deleting an existing branch.
- Renaming an existing branch.
- Forcibly moving an existing branch reference.
- Amending an existing commit.
- Rebasing existing development history.
- Squashing existing commits.
- Rewriting existing development history.
- Merging beyond the synchronization permitted by
  `REP-Rule-4`.
- Cherry-picking existing commits.
- Discarding staged, unstaged or untracked work.

The developer MUST establish that the requested operation
falls within the existing authorization before proceeding.

An authorization covering an identified sequence of
operations MAY be used throughout that sequence.

The developer MUST preserve everything outside the
authorized scope.

A restricted-operation authorization cannot independently
authorize publication, destruction of protected records or
removal of retained temporary files.

Repository operations performed against disposable,
independently constructed test fixtures remain subject to
their authorized test scope.

Such fixtures MUST remain isolated from actual host,
development and publication repositories.

<!-- dreamdata:end
code: REP-Rule-5
-->

<!-- dreamdata:end
code: SEC-2
-->

<!-- dreamdata:begin
code: SEC-3
-->

## Local commit history

<!-- dreamdata:begin
code: HIS-Rule-1
-->

### Commit boundaries

`HIS-Rule-1` · `AUT-Auth-2` · When preparing local development
commits, the developer MUST separate changes according to
their logical purpose, file category and file-level operation.

Each commit MUST contain one logical change, one file
category and one file-level operation.

Multiple related files satisfying all three conditions MAY
share a commit.

The following file-level operation classifications apply.

| Operation | Definition relative to the parent commit |
| --- | --- |
| `initial` | Introduce a previously absent file path |
| `change` | Modify an existing file path |
| `remove` | Remove an existing file path |

Adding, modifying or removing lines inside an existing file
constitutes a `change` operation.

A file move or rename constitutes the removal of the original
path and the introduction of the destination path.

The developer MUST separate those operations into their
respective commits.

The following file categories apply.

| Category | Included materials |
| --- | --- |
| Implementation | Source code, dependency manifests, tracked lockfiles and build configuration |
| Documentation | Specifications, plans, governance documents, reports and other project documentation |
| Permanent testing | Separately commissioned test harnesses, their fixtures and supporting test infrastructure |

The developer MUST separate documentation changes from
implementation changes.

Separately commissioned permanent test harnesses MUST receive
their own commits under the same file-level operation rules.

The programming language of a file does not change its
commit classification.

The developer MUST NOT combine unrelated implementation
changes solely because they share a programming language,
package, milestone or development session.

<!-- dreamdata:end
code: HIS-Rule-1
-->

<!-- dreamdata:begin
code: HIS-Rule-2
-->

### Review and attribution

`HIS-Rule-2` · `AUT-Auth-2` · Before creating a commit,
the developer MUST inspect the staged changes and establish
that every included change belongs to the intended commit.

The developer MUST preserve unrelated staged and unstaged
changes without disturbing their existing disposition.

Each commit MUST contain a meaningful description identifying
the purpose and substance of the change.

The description MUST distinguish the intended change from
unrelated development work.

Where an assignment requires traceability to a particular
specification, implementation plan or other formal record,
the developer MUST identify the applicable archive or entry
address in the commit description.

The developer MUST preserve existing author attribution.

When AI-assisted development attribution is required, the
developer MUST use the applicable Git trailer format.

    Co-Authored-By: <Verified Name> <verified-email>

The developer MUST NOT fabricate an identity, email address
or contribution to satisfy an attribution requirement.

When required commit separation produces an intermediate
commit that cannot independently build or execute, the
developer MUST identify its dependency on the remaining
changes in the commit description.

The developer MUST verify the completed commit sequence
and disclose any remaining verification gap.

Successful creation of a local commit establishes neither
integration nor owner acceptance.

<!-- dreamdata:end
code: HIS-Rule-2
-->

<!-- dreamdata:end
code: SEC-3
-->

<!-- dreamdata:begin
code: SEC-4
-->

## Implementation and environments

<!-- dreamdata:begin
code: MOD-Rule-1
-->

### Component boundaries

`MOD-Rule-1` · `AUT-Auth-2` · When implementing or refactoring
ORBITAL, the developer MUST establish distinct component
responsibilities and explicit interfaces.

The developer MUST separate independently maintained
responsibilities into appropriate language-native structures.

| Language | Applicable structures |
| --- | --- |
| Rust | Workspaces, crates, modules and source files |
| Python | Packages, subpackages, modules and source files |
| Swift | Packages, targets, modules and source files |

The developer MUST avoid accumulating unrelated
responsibilities in a single implementation file.

A helper used exclusively by one implementation MAY remain
private to that implementation.

A helper shared by multiple implementations MUST reside in
a dedicated module or package appropriate to its responsibility.

Shared helpers MUST use names reflecting their purpose.

The developer MUST avoid unnecessary duplication of behavior,
shared definitions and communication contracts.

A change to a shared or cross-language interface MUST account
for every affected producer and consumer.

The developer MUST reconcile applicable changes involving
the following.

- Message structures and serialization.
- Data types and value constraints.
- Error representations and propagation.
- Interface and protocol compatibility.
- Resource ownership and lifecycle.
- Communication and recovery behavior.
- Platform-dependent behavior.

The developer MUST establish consistency across the affected
implementations.

Any affected interface that could not be verified MUST be
identified in the resulting development report.

Implementation boundaries remain subject to the applicable
approved specifications and design decisions.

<!-- dreamdata:end
code: MOD-Rule-1
-->

<!-- dreamdata:begin
code: ENV-Rule-1
-->

### Rust

`ENV-Rule-1` · `AUT-Auth-2` · For `orbital-master` and other
Rust development activities, the developer MUST use the
designated Rust toolchain and applicable Cargo manifests.

The developer MUST respect the following project declarations
where present.

- Workspace membership.
- Crate boundaries.
- Dependency declarations.
- Dependency resolutions.
- Feature selections.
- Compilation profiles.
- Target platforms.
- Toolchain requirements.

The developer MAY perform ordinary project-scoped Cargo
operations, including dependency resolution, compilation,
formatting, linting and testing.

For affected components, the developer MUST perform the
applicable verification operations supported by the
configured environment.

| Operation | Typical command |
| --- | --- |
| Formatting verification | `cargo fmt --check` |
| Compilation verification | `cargo check` |
| Static analysis | `cargo clippy` |
| Test execution | `cargo test` |

Project-defined equivalents MAY be used.

The developer MUST select the appropriate packages, targets
and features for the affected implementation.

Unavailable or omitted verification operations MUST be
identified together with their reasons.

The developer MUST NOT independently replace the designated
toolchain, install global Cargo binaries or alter machine-wide
Rust configuration.

Missing prerequisites and restricted dependency changes
remain governed by `ENV-Rule-4`.

<!-- dreamdata:end
code: ENV-Rule-1
-->

<!-- dreamdata:begin
code: ENV-Rule-2
-->

### Python

`ENV-Rule-2` · `AUT-Auth-2` · For `orbital-agent` and all
other project Python execution, testing and package management
operations, the developer MUST use the owner-provided Python
virtual environment located at `.env/` directly beneath the
repository root.

The developer MUST constrain all Python package installation,
modification, upgrade and removal to the designated virtual
environment.

The developer MAY install Python packages required for
assigned work within that environment, subject to applicable
project dependency declarations and version constraints.

The developer MUST NOT perform any of the following operations.

- Install packages into the system Python environment.
- Install packages into the user Python environment.
- Create a replacement virtual environment.
- Substitute an unrelated virtual environment.
- Delete or recreate the designated virtual environment.
- Independently modify the designated interpreter version.
- Modify global Python interpreter configuration.

If the designated virtual environment is missing or unusable,
the developer MUST report the problem and suspend dependent
Python operations until the owner corrects the environment.

The absence of the designated Python environment does not
prevent independent Rust or Swift operations that have no
Python dependency.

<!-- dreamdata:end
code: ENV-Rule-2
-->

<!-- dreamdata:begin
code: ENV-Rule-3
-->

### Swift

`ENV-Rule-3` · `AUT-Auth-2` · When Swift development is
assigned, the developer MUST use the applicable project-defined
Swift package, Xcode project or Xcode workspace.

The developer MUST preserve the designated toolchain,
platform requirements, SDK requirements, deployment targets
and dependency resolutions.

The developer MAY perform ordinary project-scoped Swift
development operations supported by the assigned environment.

Applicable operations include the following.

- Swift package dependency resolution.
- Package compilation.
- Static analysis.
- Unit and integration testing.
- Platform-specific compilation.
- Simulator and device verification.

The developer MUST perform available verification operations
applicable to the affected targets.

The developer MUST distinguish portable Swift verification
from verification requiring macOS, Xcode, Apple platform SDKs,
simulators or physical devices.

Successful verification of portable Swift components does
not establish successful verification of platform-specific
components.

The developer MUST NOT lower deployment targets, substitute
incompatible frameworks or remove platform-specific behavior
solely to obtain a passing build.

Unavailable platform-specific verification MUST be reported
together with the environment required to complete it.

The presence of this rule does not independently authorize
the introduction of a Swift component.

<!-- dreamdata:end
code: ENV-Rule-3
-->

<!-- dreamdata:begin
code: ENV-Rule-4
-->

### Dependencies and tooling

`ENV-Rule-4` · `AUT-Auth-1` · During an authorized development
activity, the developer MAY resolve, download, build and use
dependencies already declared by the applicable approved
project manifests.

Applicable mechanisms include Cargo, Swift Package Manager
and Python package management within the designated virtual
environment.

The developer MUST respect existing version constraints,
dependency pins and applicable lockfiles.

The developer MUST inspect changes to dependency manifests
and lockfiles before committing them.

Routine dependency resolution MUST NOT introduce unrelated
dependency upgrades.

The following operations require explicit owner authorization.

- Introducing an additional non-Python dependency.
- Replacing an approved non-Python dependency.
- Upgrading a non-Python dependency beyond its authorized
  version constraints.
- Installing or replacing a language toolchain.
- Installing an SDK.
- Installing an operating-system package.
- Installing a globally available development utility.
- Changing machine-wide development settings.

An existing authorization explicitly covering the applicable
dependencies or environment preparation MAY satisfy this
requirement.

Python package changes remain governed by `ENV-Rule-2`.

Where a required dependency, toolchain or development facility
is unavailable, the developer MUST identify the missing
prerequisite and report its effect on the assignment.

Only operations dependent on the unavailable prerequisite
must be suspended.

The developer MUST NOT weaken an implementation requirement,
verification requirement or environmental isolation boundary
to compensate for a missing prerequisite.

<!-- dreamdata:end
code: ENV-Rule-4
-->

<!-- dreamdata:end
code: SEC-4
-->

<!-- dreamdata:begin
code: SEC-5
-->

## Testing and temporary files

<!-- dreamdata:begin
code: TST-Rule-1
-->

### Development checks

`TST-Rule-1` · `AUT-Auth-2` · During implementation, the
developer MAY execute existing applicable tests and create
exploratory verification procedures.

Temporary verification procedures MAY cover individual
functions, modules, packages, components, communication
interfaces or the complete system.

A test harness generated spontaneously during implementation
MUST remain temporary regardless of its completeness,
complexity or verification coverage.

The developer MUST manage temporary verification materials
according to `TMP-Rule-1`.

For each verification claim, the responsible participant
MUST identify the applicable information.

- The tested revision.
- Relevant uncommitted changes.
- The execution environment.
- The commands or verification method.
- The verification scope.
- The observed results.
- The unresolved limitations.

The participant MUST distinguish the following outcomes.

| Outcome | Meaning |
| --- | --- |
| Passed | The verification executed and satisfied its applicable criteria |
| Failed | The verification executed and violated an applicable criterion |
| Partial | Only part of the declared scope was examined |
| Blocked | An identified prerequisite prevented execution |
| Not executed | The verification was omitted or remains outstanding |

A partial result MUST identify the examined and unexamined
portions separately.

Successful compilation alone does not establish functional
correctness.

Successful temporary verification does not establish
completion of an independently required verification activity.

Formal verification reports remain subject to the applicable
DreamData profile and project governance requirements.

<!-- dreamdata:end
code: TST-Rule-1
-->

<!-- dreamdata:begin
code: TST-Rule-2
-->

### Independent permanent harnesses

`TST-Rule-2` · `AUT-Auth-2` · A developer MUST undertake
permanent comprehensive test harness development only upon
an explicit request and as a separate development effort.

This requirement applies to the following harnesses.

- Package-level test harnesses.
- Component-level test harnesses.
- Integration test harnesses.
- Cross-language compatibility test harnesses.
- System-level test harnesses.
- Permanent automated verification infrastructure.

The developer responsible for the permanent harness MUST
independently derive its coverage and expected behavior from
applicable authoritative materials.

These materials include the following where available.

- Specifications.
- Approved amendments and incorporated requirements.
- Authorized implementation changes.
- Interface definitions.
- Behavioral contracts.
- Applicable test plans.
- Acceptance criteria.

The permanent harness developer MUST NOT consult, copy, adapt,
promote or otherwise derive the permanent harness from
temporary test harnesses generated during implementation.

Where previous exposure conflicts with a required independence
boundary, the participant MUST disclose the conflict and
obtain an eligible assignment before proceeding with the
affected independent work.

When independent verification is requested, the participant
MUST preserve the specified separation between implementation,
test development and assessment.

The technical availability of implementation histories,
development memories, temporary files, external credentials
or additional branches does not override an independent
verification restriction.

Test cases requiring live services, genuine credentials,
dedicated machines or physical devices MUST remain within
the applicable authorized verification environment.

The development of a permanent harness does not independently
authorize execution against live infrastructure.

<!-- dreamdata:end
code: TST-Rule-2
-->

<!-- dreamdata:begin
code: TMP-Rule-1
-->

### Scratch files and generated outputs

`TMP-Rule-1` · `AUT-Auth-2` · When creating temporary
development materials, the participant MUST store all
participant-created scratch files under `.tmp/` directly
beneath the repository root.

Temporary materials include the following.

- Exploratory scripts.
- Experimental implementations.
- Temporary test harnesses.
- Temporary fixtures and generated input data.
- Diagnostic utilities.
- Manually captured diagnostic output.
- Intermediate analysis and comparison materials.
- Temporary reports.
- Working notes.

The participant MAY organize these materials into
subdirectories within `.tmp/`.

Separate paths MUST be used where necessary to preserve
earlier work.

The participant MUST NOT perform any of the following
operations.

- Store participant-created temporary files in global
  temporary directories.
- Store temporary files in unrelated repositories.
- Commit temporary files to project history.
- Delete temporary files.
- Overwrite temporary files to discard earlier work.
- Conceal temporary materials as permanent implementation
  files.

Temporary materials governed by this rule exclude ordinary
artifacts generated and managed by compilers, interpreters,
build systems and development tools.

| Environment | Examples of tool-managed artifacts |
| --- | --- |
| Rust | `target/`, Cargo-managed compilation artifacts |
| Python | `__pycache__/`, interpreter-generated bytecode |
| Swift | `.build/`, Xcode DerivedData |
| Testing | Framework-managed caches and execution artifacts |

Tool-managed artifacts MAY remain in their normal locations
under the applicable environmental restrictions.

The participant MUST NOT deliberately use a tool-managed
artifact location to store participant-created temporary
materials outside `.tmp/`.

Permanent verification evidence, formal project records and
other assigned deliverables remain subject to their respective
preservation requirements.

The developer MAY update `.gitignore` when necessary to
exclude temporary materials, local environments, caches and
build artifacts.

The developer MUST NOT use `.gitignore` to conceal required
source files, dependency manifests, tracked lockfiles,
permanent test harnesses or required verification evidence.

<!-- dreamdata:end
code: TMP-Rule-1
-->

<!-- dreamdata:end
code: SEC-5
-->

<!-- dreamdata:begin
code: SEC-6
-->

## Compliance

The owner or an assigned reviewer evaluates each applicable
rule separately.

The owner retains the formal decision.

Each assessment records the following information outside
the immutable input.

- The exact subject under examination.
- The applicable governance rule.
- The expected condition.
- The observed condition.
- The supporting evidence.
- The assessment outcome.

Existing evidence may satisfy a compliance check when it
adequately establishes the required condition.

Assessment evidence must exclude credentials and respect
applicable information boundaries.

A demonstrated violation of a mandatory requirement fails
the affected check.

Missing evidence leaves the check unresolved and prevents
a positive determination.

Inapplicability requires a stated reason.

A successful assessment of one requirement does not establish
compliance with another requirement.

<!-- dreamdata:begin
code: SBX-Check-1
-->

### Assignment boundary

`SBX-Check-1` · Checks `SBX-Rule-1`.

The reviewer compares the assignment, workspace identity,
applicable handoff information and available action record.

Pass when all development activities remained within their
authorized environments, applicable isolation boundaries
were preserved and every identified governance conflict
stopped the affected operation.

Fail when a participant crosses an unauthorized workspace
boundary, expands its authority through implementation
access or circumvents a prohibited operation.

<!-- dreamdata:end
code: SBX-Check-1
-->

<!-- dreamdata:begin
code: SES-Check-1
-->

### Session continuity

`SES-Check-1` · Checks `SES-Rule-1`.

The reviewer examines applicable session assignments,
communication records, connection events and resumption
instructions.

Pass when managed coordination used the designated session
and authorized channel, every session change was authorized
and any connection interruption preserved development
state until authorized resumption.

Fail when an agent independently changes its managed session,
continues affected development after a qualifying connection
loss or resumes solely because connectivity was restored.

The reviewer may establish inapplicability when the assignment
operates under authorized manual supervision without an
ORBITAL-managed coordination dependency.

<!-- dreamdata:end
code: SES-Check-1
-->

<!-- dreamdata:begin
code: REP-Check-1
-->

### Remote and configuration integrity

`REP-Check-1` · Checks `REP-Rule-1`, `REP-Rule-2`.

The reviewer examines sanitized remote inspection results,
applicable repository operations and relevant configuration
changes.

Pass when remote access used only the verified host source,
publication remained outside the development sandbox and
any configuration change was limited to permitted automatic
tracking metadata.

Fail when a participant redirects a remote, independently
modifies Git configuration, accesses the project's GitHub
repository directly or attempts an unauthorized remote write.

<!-- dreamdata:end
code: REP-Check-1
-->

<!-- dreamdata:begin
code: REP-Check-2
-->

### Branch and work preservation

`REP-Check-2` · Checks `REP-Rule-3`, `REP-Rule-4`.

The reviewer compares permitted branches, explicit
information exclusions, starting and ending references,
working-tree observations and applicable index state.

Pass when branch access respected the assigned scope,
modifications remained within authorized development branches,
ordinary synchronization used matching fast-forwards and
unrelated work survived.

Fail when excluded development history is retrieved,
a pinned baseline is displaced, an unauthorized branch is
modified or unrelated work is lost.

<!-- dreamdata:end
code: REP-Check-2
-->

<!-- dreamdata:begin
code: REP-Check-3
-->

### Restricted operations

`REP-Check-3` · Checks `REP-Rule-5`.

The reviewer compares each restricted operation with its
prior owner authorization, affected references, applicable
repository state and resulting changes.

Pass when the operation and target were explicitly covered
by the authorization and all material outside the authorized
scope remained protected.

For isolated repository test fixtures, the reviewer examines
the fixture boundary and assigned test scope.

Fail when an operation exceeds its authorization or a test
fixture affects an actual development, host or publication
repository outside its permitted scope.

<!-- dreamdata:end
code: REP-Check-3
-->

<!-- dreamdata:begin
code: HIS-Check-1
-->

### Commit inspection

`HIS-Check-1` · Checks `HIS-Rule-1`, `HIS-Rule-2`.

The reviewer examines applicable staged changes,
parent-relative file changes, commit descriptions,
attribution and verification results.

File-level operation classification is assessed with rename
detection disabled where necessary to establish the underlying
path additions and removals.

Pass when each commit respects the required logical,
category and operation boundaries, explains its purpose,
preserves unrelated work and contains accurate attribution.

Any intermediate build dependency and final verification
gap must be disclosed.

Fail when incompatible operations or categories are combined,
unrelated changes are included, an attribution is fabricated
or a required separation is bypassed.

<!-- dreamdata:end
code: HIS-Check-1
-->

<!-- dreamdata:begin
code: MOD-Check-1
-->

### Interface consistency

`MOD-Check-1` · Checks `MOD-Rule-1`.

The reviewer examines component responsibilities, module
boundaries, helper consumers, interface definitions and
applicable cross-component verification results.

Pass when responsibilities remain distinct, shared behavior
has an identifiable implementation location and affected
interfaces agree with their governing contracts.

Fail when independently maintained responsibilities are
improperly combined, shared definitions diverge or an
implementation violates an applicable interface contract.

Missing evidence of cross-component compatibility leaves
the affected determination unresolved.

<!-- dreamdata:end
code: MOD-Check-1
-->

<!-- dreamdata:begin
code: ENV-Check-1
-->

### Language environments

`ENV-Check-1` · Checks `ENV-Rule-1`, `ENV-Rule-2`,
`ENV-Rule-3`.

The reviewer compares the applicable toolchain versions,
interpreter paths, project manifests, target selections,
environment information and verification results against
project declarations.

Evaluate each applicable language independently.

Pass when the designated environment was used, applicable
verification operations were performed, unavailable checks
were disclosed and platform-specific claims correspond to
actual execution.

Fail when an unauthorized environment is introduced,
a platform requirement is weakened to obtain a successful
build or a verification claim exceeds the demonstrated
environment.

An unavailable platform leaves its outstanding verification
unresolved without invalidating independently established
results for other platforms.

<!-- dreamdata:end
code: ENV-Check-1
-->

<!-- dreamdata:begin
code: ENV-Check-2
-->

### Dependency changes

`ENV-Check-2` · Checks `ENV-Rule-4`.

The reviewer examines dependency manifest changes, lockfile
changes, installation destinations, toolchain modifications
and applicable owner authorizations.

Pass when dependency resolution respected the approved
constraints, every restricted change was authorized and
no unrelated upgrade occurred.

Fail when an unauthorized dependency, toolchain, SDK,
global utility or machine-wide setting is introduced or
modified.

<!-- dreamdata:end
code: ENV-Check-2
-->

<!-- dreamdata:begin
code: TST-Check-1
-->

### Verification claims

`TST-Check-1` · Checks `TST-Rule-1`.

The reviewer compares each verification claim with the
tested source, environment, execution method, observed
output and applicable acceptance criteria.

Pass when the reported outcomes and limitations accurately
represent the executed checks and all exploratory harnesses
retain their temporary classification.

Fail when an omitted, unavailable or failed check is
represented as successful, an incomplete assessment is
represented as comprehensive or a temporary harness is
misrepresented as an independently developed permanent
harness.

An accurate account of a failing test can satisfy this
reporting check.

The failure of the tested implementation remains separately
recorded.

<!-- dreamdata:end
code: TST-Check-1
-->

<!-- dreamdata:begin
code: TST-Check-2
-->

### Harness independence

`TST-Check-2` · Checks `TST-Rule-2`.

The reviewer examines the permanent harness request,
assignment boundary, permitted information sources,
coverage mapping, test design and available provenance.

Pass when permanent harness development was explicitly
requested, separately undertaken and independently derived
without consulting temporary implementation harnesses.

Fail when a temporary harness is copied, adapted, promoted
or used as a design reference for the permanent harness.

Fail when an applicable independent assessment boundary is
violated or an unauthorized live environment is used.

An inability to establish the required independence leaves
the applicable determination unresolved.

<!-- dreamdata:end
code: TST-Check-2
-->

<!-- dreamdata:begin
code: TMP-Check-1
-->

### Artifact retention

`TMP-Check-1` · Checks `TMP-Rule-1`.

The reviewer compares applicable scratch paths, tool-managed
output locations, retained materials, ignore rules and
tracked repository changes.

Pass when participant-created temporary materials remain
under `.tmp/`, outside project commits, and required
deliverables remain visible and preserved.

Fail when temporary materials are stored outside their
permitted location, committed, deleted or deliberately
overwritten to discard earlier work.

Fail when excluded paths conceal required implementation,
documentation, permanent verification materials or evidence.

Ordinary tool-managed artifacts remain distinguishable from
participant-created temporary materials.

<!-- dreamdata:end
code: TMP-Check-1
-->

<!-- dreamdata:end
code: SEC-6
-->

<!-- dreamdata:begin
code: SEC-7
-->

## Exceptions and change

This revision permits no waivers.

Explicit authorization required by a rule constitutes a
prerequisite within that rule.

An existing authorization covering the applicable operation,
target and scope satisfies that prerequisite.

An approval of a specification, design document,
implementation plan or verification plan does not
independently remove a development restriction.

A general instruction to complete an assignment does not
authorize a prohibited operation.

No participant may independently reinterpret, suspend or
weaken this document.

Only Albus Xiao may issue a successor to this development
governance document.

Comments and amendment proposals remain available under
the applicable DreamData companion profiles.

Any change to the immutable content requires a new unused
revision identity with independently initialized Approval
and Progress histories.

The receiving revision preserves the following information.

- Applicable predecessor relationships.
- Surviving semantic entry identities.
- The exact scope of incorporated amendments.
- Historical decisions and attribution.
- Applicable replacement and transition conditions.

Before issuing a replacement, the owner assesses the effects
on the following.

- Active development assignments.
- Repository and branch management.
- Development environment configuration.
- Existing language toolchains.
- Dependency management.
- Outstanding implementation obligations.
- Independent verification assignments.
- Permanent test harnesses.
- Temporary material retention.
- Applicable historical records.

The successor identifies which affected activities may
continue, which require revalidation and which must stop.

Governance review is complete only after effective
conditions, authorities, compliance criteria and the change
route have been verified and the stated issuance work has
been completed.

Ongoing development compliance remains a separate
undertaking.

<!-- dreamdata:end
code: SEC-7
-->

<!-- dreamdata:end
code: DOC
-->