<!-- dreamdata:archive
format: dreamdata
schema: "1.0.0"
archive: ORB-G-0-R-1
meanings:
  Project: ORBITAL
  TopClass: Governance document
  TopClassVersion: 0
  SecondClass: Revision
  SecondClassVersion: 1
title: "ORBITAL project governance framework"
purpose: "Establish ORBITAL authority, document identity, decision rights, traceability and change control under DreamData."
owner: "Albus Xiao"
created_at: "2026-12-26T23:08:17Z"
related_files:
  - relation: follows
    archive: DD-H-0-R-1
  - relation: follows
    archive: DD-H-1-R-1
-->

<!-- dreamdata:status:begin
-->

<!-- dreamdata:approval:begin
-->

<!-- dreamdata:status
sequence: 1
state: unreviewed
changed_at: "2026-12-26T23:08:17Z"
actor:
  type: agent
  id: "ORB:Codex:governance"
  name: Codex
  session_id: null
ground: "The owner requested a draft. No approval review of this exact version has been requested."
related_files: null
-->

<!-- dreamdata:approval:end
-->

<!-- dreamdata:progress:begin
-->

<!-- dreamdata:status
sequence: 1
state: drafted
changed_at: "2026-12-26T23:08:17Z"
actor:
  type: agent
  id: "ORB:Codex:governance"
  name: Codex
  session_id: null
ground: "The framework has been drafted. Formal governance review and issuance have not begun."
related_files: null
-->

<!-- dreamdata:progress:end
-->

<!-- dreamdata:status:end
-->

<!-- dreamdata:table
contexts:
  AUT: "Project authority and delegation"
  BAS: "Governing instruments and applicability"
  DOC: "ORBITAL records and logical identity"
  WRK: "Assignments and continuity"
  DEC: "Approval and progress"
  TRC: "Obligation and evidence coverage"
  CHG: "Policy changes and succession"
entries:
  Auth: {meaning: Authority, role: authority}
  Rule: {meaning: Rule, role: rule}
  Check: {meaning: Compliance, role: compliance}
nodes:
  - {code: DOC, type: document, parent: null, title: "ORBITAL project governance framework"}
  - {code: SEC-1, type: section, parent: DOC, role: mandate, title: "Mandate"}
  - {code: AUT-Auth-1, type: entry, parent: SEC-1, context: AUT, entry: Auth, number: 1, title: "Project owner"}
  - {code: AUT-Auth-2, type: entry, parent: SEC-1, context: AUT, entry: Auth, number: 2, title: "Assigned participants"}
  - {code: SEC-2, type: section, parent: DOC, role: rule_group, title: "Governing authority"}
  - {code: BAS-Rule-1, type: entry, parent: SEC-2, context: BAS, entry: Rule, number: 1, title: "DreamData adoption"}
  - {code: BAS-Rule-2, type: entry, parent: SEC-2, context: BAS, entry: Rule, number: 2, title: "Precedence and conflicts"}
  - {code: AUT-Rule-1, type: entry, parent: SEC-2, context: AUT, entry: Rule, number: 1, title: "Delegation"}
  - {code: SEC-3, type: section, parent: DOC, role: rule_group, title: "Project records"}
  - {code: DOC-Rule-1, type: entry, parent: SEC-3, context: DOC, entry: Rule, number: 1, title: "Classification and allocation"}
  - {code: DOC-Rule-2, type: entry, parent: SEC-3, context: DOC, entry: Rule, number: 2, title: "Project contexts"}
  - {code: DOC-Rule-3, type: entry, parent: SEC-3, context: DOC, entry: Rule, number: 3, title: "Authoritative sources"}
  - {code: SEC-4, type: section, parent: DOC, role: rule_group, title: "Work and decisions"}
  - {code: WRK-Rule-1, type: entry, parent: SEC-4, context: WRK, entry: Rule, number: 1, title: "Assignment and resumption"}
  - {code: DEC-Rule-1, type: entry, parent: SEC-4, context: DEC, entry: Rule, number: 1, title: "Formal approval"}
  - {code: DEC-Rule-2, type: entry, parent: SEC-4, context: DEC, entry: Rule, number: 2, title: "Independent histories"}
  - {code: TRC-Rule-1, type: entry, parent: SEC-4, context: TRC, entry: Rule, number: 1, title: "Coverage and evidence"}
  - {code: CHG-Rule-1, type: entry, parent: SEC-4, context: CHG, entry: Rule, number: 1, title: "Adoption and succession"}
  - {code: CHG-Rule-2, type: entry, parent: SEC-4, context: CHG, entry: Rule, number: 2, title: "Framework transition"}
  - {code: SEC-5, type: section, parent: DOC, role: compliance, title: "Compliance"}
  - {code: BAS-Check-1, type: entry, parent: SEC-5, context: BAS, entry: Check, number: 1, title: "Authority and precedence"}
  - {code: AUT-Check-1, type: entry, parent: SEC-5, context: AUT, entry: Check, number: 1, title: "Scope of work"}
  - {code: DOC-Check-1, type: entry, parent: SEC-5, context: DOC, entry: Check, number: 1, title: "Identity and declarations"}
  - {code: DOC-Check-2, type: entry, parent: SEC-5, context: DOC, entry: Check, number: 2, title: "Source resolution"}
  - {code: DEC-Check-1, type: entry, parent: SEC-5, context: DEC, entry: Check, number: 1, title: "Decision integrity"}
  - {code: TRC-Check-1, type: entry, parent: SEC-5, context: TRC, entry: Check, number: 1, title: "Claim reconciliation"}
  - {code: CHG-Check-1, type: entry, parent: SEC-5, context: CHG, entry: Check, number: 1, title: "Change reconciliation"}
  - {code: CHG-Check-2, type: entry, parent: SEC-5, context: CHG, entry: Check, number: 2, title: "Issuance decision"}
  - {code: SEC-6, type: section, parent: DOC, role: change_control, title: "Exceptions and change"}
-->

<!-- dreamdata:begin
code: DOC
-->

# ORBITAL project governance framework

This framework defines who can make decisions for ORBITAL,
which records govern an assignment and how a later reviewer
can reconstruct the decision.

<!-- dreamdata:begin
code: SEC-1
-->

## Mandate

Albus Xiao, owner of ORBITAL (`ORB`), is the issuing authority.

The jurisdiction of this framework covers ORBITAL project
decisions, formal records and assigned work across all
components, repositories, branches, sessions and environments.

It applies to the owner, contributors, reviewers, agents and
services acting for the project.

This revision takes effect when the owner's explicit approval
of this exact version is validly recorded.

It remains effective until revocation or effective replacement.

Its initial issuance rests on the owner's project authority
and the two DreamData instruments identified in the archive.

It requires no prior ORBITAL policy or running ORBITAL service.

<!-- dreamdata:begin
code: AUT-Auth-1
-->

### Project owner

`AUT-Auth-1` · Albus Xiao holds final project authority through
ownership of ORBITAL.

The project owner exercises authority over the following
responsibilities.

- Establishing the project's objectives and boundaries.
- Issuing and revising project governance.
- Deciding formal document approval.
- Resolving conflicting project requirements.
- Establishing and modifying development assignments.
- Delegating bounded operational and technical decisions.
- Determining the disposition of unresolved project decisions.
- Authorizing integration, release and publication.

The owner's authority extends only to ORBITAL and cannot
alter DreamData's reserved instruments.

The owner retains accountability for decisions made under
the authority of this framework.

<!-- dreamdata:end
code: AUT-Auth-1
-->

<!-- dreamdata:begin
code: AUT-Auth-2
-->

### Assigned participants

`AUT-Auth-2` · Contributors, reviewers, agents and services
derive authority from an identifiable owner assignment or
permitted delegation.

Within the limits of that authority, assigned participants
may perform technical work, make delegated decisions, prepare
records, report progress and request review.

A reviewer assesses evidence and recommends a disposition.

An assigned participant may exercise more than one role
where the assignment permits it and applicable independence
requirements remain satisfied.

These roles confer no independent power to issue project
governance or formally approve a document.

The implementation of an ORBITAL capability does not grant
the implementing participant the corresponding operational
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

## Governing authority

<!-- dreamdata:begin
code: BAS-Rule-1
-->

### DreamData adoption

`BAS-Rule-1` · `AUT-Auth-1` · For formal ORBITAL records under
this framework, the responsible author or reviewer MUST apply
`DD-H-0-R-1` first and the applicable profile in `DD-H-1-R-1`
second.

ORBITAL adopts the following exact governing instruments.

| Instrument | Governing responsibility |
| --- | --- |
| `DD-H-0-R-1` | Universal document structure, syntax, classification, identity, relationships and preservation |
| `DD-H-1-R-1` | Document profiles, content obligations, lifecycle requirements and decision criteria |

The adopted DreamData release is `0.1.0-alpha`.

The applicable document schema is `1.0.0`.

The experimental adoption of these instruments permits their
practical application within ORBITAL.

It does not establish qualification of DreamData for a stable
release or completion of every underlying verification activity.

ORBITAL MUST NOT perform any of the following operations.

- Create or redefine a Hypothesis.
- Modify a released Hypothesis or its status histories.
- Weaken universal document requirements.
- Redefine an existing DreamData classification or relationship.
- Extend an archive or event record with unauthorized fields.
- Silently adopt a later DreamData release.
- Interpret a project-specific rule as authority over DreamData.

ORBITAL MAY introduce project-specific terminology,
classification extensions and additional obligations where
the adopted instruments permit them and an applicable profile
authority has been established.

Historical records MUST be interpreted under the authorities
in force when they were generated.

<!-- dreamdata:end
code: BAS-Rule-1
-->

<!-- dreamdata:begin
code: BAS-Rule-2
-->

### Precedence and conflicts

`BAS-Rule-2` · `AUT-Auth-1` · Before relying on an instruction,
each participant MUST establish which authorities are effective
for the subject.

The following precedence applies within ORBITAL's jurisdiction.

| Level | Authority | Responsibility |
| --- | --- | --- |
| 1 | Adopted DreamData Hypotheses | Universal and document-specific governance |
| 2 | ORBITAL project governance framework | Project authority and common obligations |
| 3 | Applicable subordinate governance | Domain-specific obligations and restrictions |
| 4 | Applicable approved specifications and governing decisions | Required behavior and authorized design boundaries |
| 5 | Authorized plans and assignments | Execution scope and permitted work |
| 6 | Operational instructions and working materials | Execution within established authority |

The two adopted Hypotheses govern their respective domains
under their declared allocation of responsibilities.

A subordinate instrument MUST remain within every applicable
superior authority.

A document's classification, approval status, revision number,
creation time or apparent specificity does not independently
establish precedence.

A design, plan, prompt, agent memory, generated instruction,
tool output or historical implementation MUST NOT expand the
authority granted by superior instruments.

An assignment MAY impose narrower restrictions.

When applicable instructions conflict or their authority is
uncertain, the responsible participant MUST perform the
following actions.

1. Preserve the affected work and available evidence.
2. Identify the conflicting sources and their exact versions
   where applicable.
3. Identify the affected obligation or operation.
4. Suspend the affected action.
5. Refer the unresolved decision to the owner.

Independent authorized work MAY continue.

The affected action MAY resume when the conflict has been
resolved through an applicable authoritative decision or
governance change.

<!-- dreamdata:end
code: BAS-Rule-2
-->

<!-- dreamdata:begin
code: AUT-Rule-1
-->

### Delegation

`AUT-Rule-1` · `AUT-Auth-1` · When conferring decision rights
or delegating work, the grantor MUST identify the following
information.

- The recipient.
- The assigned task or responsibility.
- The permitted decisions and operations.
- The applicable limitations.
- The condition under which the authority ends.
- Any permission to delegate further.

A task instruction containing the necessary information is
sufficient to establish a bounded assignment.

Each delegation MUST remain within its source authority.

An assigned participant MAY independently resolve decisions
within the delegated scope without requesting repeated
authorization for operations already permitted.

The participant MUST refer decisions exceeding that scope
to the competent authority.

A participant MUST NOT infer authority from any of the
following circumstances.

- A role name or role assignment alone.
- An available software capability.
- An available credential.
- Access to a repository or execution environment.
- The permissions of another agent or session.
- A previously completed assignment.
- A successful technical operation.
- The absence of an objection.

Reassignment ends the previous role's authority for the
transferred work.

A change of agent, provider, process, session or execution
environment does not independently expand the assignment.

<!-- dreamdata:end
code: AUT-Rule-1
-->

<!-- dreamdata:end
code: SEC-2
-->

<!-- dreamdata:begin
code: SEC-3
-->

## Project records

<!-- dreamdata:begin
code: DOC-Rule-1
-->

### Classification and allocation

`DOC-Rule-1` · `AUT-Auth-1` · At generation, the author MUST
classify each formal ORBITAL record according to its purpose.

The project code is `ORB`.

Its expanded project name is `ORBITAL`.

The canonical filename follows the form
`ORB-<TopClass>-<Number>-<SecondClass>-<Number>.ddoc.md`
under the adopted DreamData archive grammar.

The following top classes are available under the adopted
profiles.

| Code | Classification | ORBITAL application |
| --- | --- | --- |
| `G` | Governance document | Project and domain governance |
| `S` | Specification | Behavioral and technical requirements |
| `I` | Implementation plan | Authorized implementation planning |
| `D` | Design document | Architecture and technical decisions |
| `T` | Test plan | Verification planning |
| `V` | Verification report | Actual verification outcomes |
| `O` | Operational guide | Reproducible operating procedures |
| `P` | Prompt document | Reusable agent instructions |
| `N` | Notes | Observations and supporting analysis |
| `E` | Evidence record | Preserved evidence and provenance |
| `L` | Local Only | Local work, continuity and handoff |

The `H` classification remains reserved for DreamData.

The following governance families have reserved purposes.

| Family | Responsibility |
| --- | --- |
| `ORB-G-0` | ORBITAL project governance framework |
| `ORB-G-1` | ORBITAL development governance |

Reservation of a family does not establish the existence,
approval or applicability of a document in that family.

Allocate further governance families from 2 and other top
classes independently from 1.

Within each family, allocate the following series independently
from 1.

| Code | Classification | Responsibility |
| --- | --- | --- |
| `R` | Revision | Actual document |
| `C` | Comments | Assessment of an eligible existing version |
| `A` | Amendment | Proposed changes against an eligible baseline |

The owner or designated allocator MUST resolve competing
allocations before generation and MUST NOT reuse retired
identities.

Document identities MUST remain independent of the following.

- Product release versions.
- Development milestone identifiers.
- Implementation stages.
- Repository branch names.
- Git commit identifiers.
- Agent session identifiers.
- DreamData schema versions.

A correspondence between these identifiers MAY be recorded
through permitted metadata or explicit supporting records.

A matching number alone establishes no correspondence.

<!-- dreamdata:end
code: DOC-Rule-1
-->

<!-- dreamdata:begin
code: DOC-Rule-2
-->

### Project contexts

`DOC-Rule-2` · `AUT-Auth-1` · When declaring semantic entries,
authors MUST use the selected profile's required symbols and
define each independently tracked subject locally.

The following shared logical context keys establish consistent
terminology for ORBITAL's principal engineering subjects.

| Key | Subject |
| --- | --- |
| `SBX` | Sandbox lifecycle and isolation |
| `REP` | Repository access and integration |
| `SES` | Session continuity and recovery |
| `COL` | Coordination and role assignment |
| `PLG` | Plugin contracts and lifecycle |
| `USE` | Resource and token accounting |

When using a shared key, the author MUST retain its project
meaning.

The presence of a subject in this vocabulary creates no
feature requirement or implementation obligation.

Additional meaningful context keys MAY be declared for
independently tracked subjects.

An applicable profile's required vocabulary takes precedence.

Each document MUST independently declare the contexts and
entry symbols it uses.

Authors MUST distinguish the following concepts.

- Logical membership through `context`.
- Semantic meaning through `entry`.
- Stable identity through `number` and `code`.
- Structural placement through `parent`.

A change of section or physical position MUST preserve the
identity of a surviving semantic entry.

A change of logical subject or semantic kind requiring a
different code MUST receive a distinct identity.

Matching context names, entry symbols, numbers or headings
across documents establish no cross-document relationship.

<!-- dreamdata:end
code: DOC-Rule-2
-->

<!-- dreamdata:begin
code: DOC-Rule-3
-->

### Authoritative sources

`DOC-Rule-3` · `AUT-Auth-1` · When generating a governed
record, the author MUST identify the applicable superior
instruments and record the required outgoing relationships
in its archive.

Each applicable governing instrument MUST receive a `follows`
relationship to its exact version.

Subordinate ORBITAL governance documents MUST identify the
effective revision of this framework.

Use a declared fragment when the asserted responsibility
concerns a narrower target.

A record MUST NOT establish a governing relationship to itself.

Authors and reviewers MUST distinguish the following categories.

| Category | Permitted reliance |
| --- | --- |
| Effective governance | Governing authority within its jurisdiction |
| Applicable approved requirements | Current implementation or decision obligations |
| Approved supporting documents | Authority within their defined purpose |
| Unapproved documents | Review, analysis and authorized preparatory work |
| Historical records | Historical interpretation and permitted reference |
| Informal working materials | Context and assistance within existing authority |

The approval of a document applies to its exact immutable
version and the scope of the recorded decision.

Informal discussion, working memory, previous implementation
plans and archived prototypes retain their historical purpose.

A participant relying on earlier material for a current
obligation MUST identify the current authority adopting that
material.

The availability of historical information does not
independently reactivate superseded requirements, earlier
development milestones or abandoned implementation decisions.

A non-local record MUST remain usable without any direct or
indirect dependency on Local Only material.

Material promoted from a Local Only source MUST satisfy the
applicable DreamData promotion and preservation requirements.

<!-- dreamdata:end
code: DOC-Rule-3
-->

<!-- dreamdata:end
code: SEC-3
-->

<!-- dreamdata:begin
code: SEC-4
-->

## Work and decisions

<!-- dreamdata:begin
code: WRK-Rule-1
-->

### Assignment and resumption

`WRK-Rule-1` · `AUT-Auth-2` · Before starting, resuming or
accepting transferred work, the assignee MUST establish the
following information.

- The current assignment and its authority.
- The applicable governance instruments.
- The exact document baselines governing the work.
- The permitted scope of implementation or other activity.
- Outstanding decisions affecting continuation.
- Applicable independence and information boundaries.
- The disposition of previously completed or interrupted work.

The assignee MUST recheck affected prerequisites when the
assignment, governing version or authority changes.

A handoff MAY transfer information necessary to continue an
assignment within its established boundaries.

A handoff MUST NOT independently confer additional authority,
reinstate an expired assignment or override an independence
requirement.

Approval of document content alone grants no permission to
execute, integrate, publish or release.

One owner instruction MAY authorize several actions when
their scope is identifiable.

Existing authorization remains usable within its stated
limits.

An assignment involving independent assessment MUST preserve
the applicable independence requirements throughout delegation,
execution, handoff and resumption.

<!-- dreamdata:end
code: WRK-Rule-1
-->

<!-- dreamdata:begin
code: DEC-Rule-1
-->

### Formal approval

`DEC-Rule-1` · `AUT-Auth-1` · The owner or an assigned
requester MAY submit an exact document version for formal
review with an identified review scope.

Only the project owner MAY perform the following formal
decisions concerning ORBITAL documents.

- Approval.
- Rejection.
- Revocation of approval.

The requester or owner MAY withdraw an outstanding approval
request before a decision.

Before approval, the owner MUST apply the selected document
profile's approval criteria.

For governance documents, the assessment includes the following.

- Jurisdiction.
- Consistency with superior authority.
- Enforceability.
- Accountability.
- Limits of delegated decisions.
- Applicable exception and change mechanisms.

The approval decision MUST identify the exact version under
consideration and its grounds.

Approval of one document MUST NOT be interpreted as approval
of another document, including a document within the same
family.

The following distinctions apply.

| Decision | Effect |
| --- | --- |
| Approval of a specification | Accepts its defined requirements |
| Approval of a design | Accepts its documented design decisions within scope |
| Approval of an implementation plan | Accepts its planned work and verification approach |
| Approval of a test plan | Accepts its verification design |
| Approval of a verification report | Accepts its account of actual results |
| Approval of comments | Accepts the assessment within its stated boundary |
| Approval of an amendment | Accepts the identified proposed change set |
| Approval of governance | Accepts the policy subject to its effective conditions |

Approval of a verification report remains possible when the
report accurately documents failure.

Approval of an amendment does not establish incorporation.

Approval of comments does not decide the approval of their
target.

Revocation ends further reliance on the affected approval.

Any resulting change to Progress MUST be recorded separately
when the corresponding work transition actually occurs.

<!-- dreamdata:end
code: DEC-Rule-1
-->

<!-- dreamdata:begin
code: DEC-Rule-2
-->

### Independent histories

`DEC-Rule-2` · `AUT-Auth-1`, `AUT-Auth-2` · When recording
a status change, the authorized recorder MUST preserve the
actual actor, UTC time, grounds and supporting relationships.

Every newly generated eligible ORBITAL document MUST
independently initialize its histories.

| History | Initial sequence | Initial state |
| --- | --- | --- |
| Approval | 1 | `unreviewed` |
| Progress | 1 | `drafted` |

For subsequent changes, the recorder MUST append exactly one
genuine direct transition to one history at a time.

The recorder MUST preserve prior events, their order and
all immutable content.

The permitted transitions and event requirements are governed
by the adopted DreamData instruments.

The responsible participant MUST NOT perform any of the
following operations.

- Skip a required intermediate state.
- Insert a fictitious event.
- Backdate an event.
- Reassign a recorded actor.
- Rewrite a historical decision.
- Copy a predecessor's histories into a successor.
- Record several transitions through one append operation.
- Infer a human decision from silence or elapsed time.
- Impersonate the owner when recording an action.

The responsible participant MUST assess Progress against
the work defined by the exact document's purpose and content.

The following claims MUST remain independently assessable.

- Structural validity.
- Profile conformance.
- Formal approval.
- Applicability.
- Work authorization.
- Implementation completion.
- Verification outcome.
- Amendment incorporation.
- Integration.
- Product release.

Governance review reaches `finished` only after the effective
conditions, authority assignments, compliance checks and
change route have been verified and the stated issuance work
has been completed.

Ongoing project compliance remains a separate undertaking.

<!-- dreamdata:end
code: DEC-Rule-2
-->

<!-- dreamdata:begin
code: TRC-Rule-1
-->

### Coverage and evidence

`TRC-Rule-1` · `AUT-Auth-2` · When claiming coverage, the
author MUST identify the exact obligations or targets within
the declared scope.

Each applicable item MUST resolve to a responsible entry or
an explicit gap, exclusion or deferral with grounds and the
applicable deciding authority.

At generation, the author MUST record each applicable outgoing
relationship in the archive.

The following relationships govern common ORBITAL engineering
activities.

| Claim | Required trace |
| --- | --- |
| Governing authority | `follows` to the applicable authority |
| Indispensable prerequisite | `requires` to the exact prerequisite |
| Informational context | `references` to the identified source |
| Design elaboration | `elaborates` to the material explained |
| Planned implementation | `plans` to the obligations undertaken |
| Planned verification | `prescribes` to the intended targets |
| Verification performed | `verifies` to the targets actually checked |
| Applied test plan | `follows` to the plan actually applied |
| Supporting evidence | `cites` to the applicable evidence |
| Independent assessment | `reviews` to the exact subject |
| Proposed change | `proposes` to the exact baseline |
| Response | `answers` to the addressed request or finding |
| Adopted amendment | `incorporates` to the adopted material |
| Actual replacement | `supersedes` to the replaced predecessor |
| Eligible content origin | `derives` to the applicable origin |

Separate factual responsibilities MUST receive separate
relationship records.

A whole-file relationship alone MUST NOT establish entry-level
coverage.

An assessment MUST disclose the boundary of its examination.

A verification report MUST distinguish actual execution from
planned, unavailable or omitted verification.

A missing check or unresolved dependency MUST NOT count as
verified.

A failed check records an execution and MUST NOT count as
a pass.

The applicable document profile's additional relationship
and evidence requirements remain in force.

Relationships arising exclusively from subsequent status
events MUST use the applicable event relationship catalog.

<!-- dreamdata:end
code: TRC-Rule-1
-->

<!-- dreamdata:begin
code: CHG-Rule-1
-->

### Adoption and succession

`CHG-Rule-1` · `AUT-Auth-1` · When adopting a formal amendment,
the owner MUST identify the accepted scope.

The responsible author MUST distinguish the following
activities.

1. Identifying an issue.
2. Assessing the issue.
3. Proposing a change.
4. Deciding the proposed change.
5. Incorporating the accepted material.
6. Verifying the receiving content.

For any content change, including a correction to a generated
draft, the author MUST generate a fresh eligible version with
independent histories.

The author MUST preserve the predecessor and use `supersedes`
only for actual replacement within the same family and series.

The author MUST record `incorporates` for adopted amendment
material.

Partial adoption requires exact change-level targets.

Acceptance of a subset MUST NOT establish approval of an
unchanged larger proposal.

The reviewer MUST compare the accepted decision with the
receiving text and preserve omissions, discrepancies and
unresolved differences separately.

Approval of a proposal does not approve the receiving revision.

A new version MUST NOT silently retarget historical decisions,
references, findings, proposals or assignments.

When the target baseline changes before adoption, the
responsible participant MUST reassess the affected references
and determine whether the original proposal remains applicable.

A necessary correction to historical attribution or recorded
content MUST follow the applicable DreamData correction
procedure.

<!-- dreamdata:end
code: CHG-Rule-1
-->

<!-- dreamdata:begin
code: CHG-Rule-2
-->

### Framework transition

`CHG-Rule-2` · `AUT-Auth-1` · Before issuing a successor to
this framework, the owner MUST assess the proposed revision
against superior authority.

The assessment MUST identify the affected governance
documents, specifications, assignments, decisions and
ongoing work.

For every affected item, the transition provisions MUST
establish one of the following dispositions.

- Continued applicability.
- Continued applicability within explicitly retained limits.
- Revalidation before further reliance.
- Replacement through an eligible successor.
- Suspension of the affected activity.
- Termination of the affected undertaking.

The disposition MUST identify its basis and applicable
authority.

A change of the adopted DreamData baseline MUST identify the
new released instruments and account for the following.

- Compatibility of existing document classifications.
- Changes to required profiles.
- Changes to relationship semantics.
- Changes to lifecycle requirements.
- Preservation of historical interpretations.
- Required migration work.
- Validation of migrated records.
- Effects on ongoing assignments.

A transition MUST NOT retroactively rewrite an existing
record or represent an earlier decision as having occurred
under a later governance revision.

Participants MUST NOT waive this framework.

<!-- dreamdata:end
code: CHG-Rule-2
-->

<!-- dreamdata:end
code: SEC-4
-->

<!-- dreamdata:begin
code: SEC-5
-->

## Compliance

The owner or an assigned reviewer assesses each applicable
rule separately.

The owner retains the formal decision.

Each assessment identifies the following information outside
the immutable input.

- The exact subject.
- The applicable governance rule.
- The expected condition.
- The observed condition.
- The supporting evidence.
- The assessment outcome.

A contradicted mandatory requirement fails.

Missing evidence leaves the affected check unresolved and
prevents a positive determination.

Inapplicability requires a recorded reason.

A successful assessment of one obligation does not establish
compliance with another obligation.

<!-- dreamdata:begin
code: BAS-Check-1
-->

### Authority and precedence

`BAS-Check-1` · Checks `BAS-Rule-1`, `BAS-Rule-2`.

The reviewer compares the applicable governing instruments,
their exact versions, authority relationships and recorded
conflict decisions.

Pass each rule only when the adopted instruments govern in
their applicable order, subordinate requirements remain
within superior authority and no affected action relies on
an unresolved conflict.

Reject reliance on an unauthorized governance version,
an impermissible extension or a displaced superior obligation.

<!-- dreamdata:end
code: BAS-Check-1
-->

<!-- dreamdata:begin
code: AUT-Check-1
-->

### Scope of work

`AUT-Check-1` · Checks `AUT-Rule-1`, `WRK-Rule-1`.

The reviewer compares the assignment, delegation chain,
applicable handoff information, current authorization and
actual actions.

Pass when each grant has an identifiable source and boundary,
every action falls within current authority and applicable
baseline and independence requirements remain satisfied.

Fail when a participant independently expands its assignment,
continues under expired authority or violates an established
independence boundary.

<!-- dreamdata:end
code: AUT-Check-1
-->

<!-- dreamdata:begin
code: DOC-Check-1
-->

### Identity and declarations

`DOC-Check-1` · Checks `DOC-Rule-1`, `DOC-Rule-2`.

The reviewer compares the canonical filename, archive,
allocation history, selected profile, declaration table,
visible spans and any applicable predecessor.

Pass when the archive identity is unique, the classification
and contexts are correct, every required declaration resolves
and surviving logical identifiers retain their meaning.

Fail when an identity is reused, a classification is
misrepresented, a required declaration is missing or a
surviving entry has been silently reassigned.

<!-- dreamdata:end
code: DOC-Check-1
-->

<!-- dreamdata:begin
code: DOC-Check-2
-->

### Source resolution

`DOC-Check-2` · Checks `DOC-Rule-3`.

The reviewer resolves outgoing relationships and examines
the content relied upon, including applicable governing
decisions and historical sources.

Pass when controlling versions are exact, each inherited
obligation has a current authoritative basis and non-local
use requires no Local Only source.

Fail when an obsolete decision is treated as current,
a governing relationship is circular through self-reference
or historical availability is treated as independent
authorization.

<!-- dreamdata:end
code: DOC-Check-2
-->

<!-- dreamdata:begin
code: DEC-Check-1
-->

### Decision integrity

`DEC-Check-1` · Checks `DEC-Rule-1`, `DEC-Rule-2`.

The reviewer compares the approval request, competent
authority's decision, supporting records, applicable profile,
independent histories and previously saved bytes for an
append operation.

Pass when each actor had the necessary authority, every
transition is genuine and permitted, and each claimed
approval or completion satisfies its own decision criteria.

Fail when a decision is fabricated, a required transition is
skipped, a historical event is altered or one lifecycle
dimension is used to establish another without supporting
authority.

<!-- dreamdata:end
code: DEC-Check-1
-->

<!-- dreamdata:begin
code: TRC-Check-1
-->

### Claim reconciliation

`TRC-Check-1` · Checks `TRC-Rule-1`.

The reviewer compares the complete selected set of obligations
with explicit entry mappings, relationship targets, assessment
results and supporting evidence.

Pass when every applicable item has a supported disposition,
each relationship expresses the responsibility actually
claimed and no missing or failed check is represented as
successful verification.

Fail when coverage is inferred solely from a whole-file
relationship, an unperformed check receives a verification
claim or an evidence record cannot substantiate the asserted
result.

<!-- dreamdata:end
code: TRC-Check-1
-->

<!-- dreamdata:begin
code: CHG-Check-1
-->

### Change reconciliation

`CHG-Check-1` · Checks `CHG-Rule-1`.

The reviewer compares the predecessor, applicable proposals,
owner decision, receiving content and comparison record.

Pass when the accepted scope, actual incorporation, lineage,
preserved history and recorded differences agree, with any
divergence explicitly resolved.

Fail when an unaccepted proposal is represented as adopted,
a receiving revision inherits approval without a separate
decision or a historical source is rewritten to conceal a
difference.

<!-- dreamdata:end
code: CHG-Check-1
-->

<!-- dreamdata:begin
code: CHG-Check-2
-->

### Issuance decision

`CHG-Check-2` · Checks `CHG-Rule-2`.

The owner compares the proposed successor, superior
instruments, authority records, affected work inventory and
transition provisions.

Pass when issuance is within the owner's jurisdiction,
no superior requirement is displaced, every affected
activity has an applicable disposition and any migration
preserves historical meaning.

Fail when a proposed transition lacks authority, silently
changes the governing baseline, omits affected obligations
or requires unauthorized historical modification.

<!-- dreamdata:end
code: CHG-Check-2
-->

<!-- dreamdata:end
code: SEC-5
-->

<!-- dreamdata:begin
code: SEC-6
-->

## Exceptions and change

This framework permits no waivers.

A subordinate governance document may permit exceptions
only within its own jurisdiction and under the applicable
DreamData exception requirements.

No subordinate exception can suspend this framework or
either governing Hypothesis.

Only Albus Xiao may issue a successor to this framework.

Contributors may submit comments or amendment proposals
against the exact applicable baseline.

The incumbent framework governs the change procedure.

The transition assessment is defined in `CHG-Rule-2`.

A successor takes effect under its stated effective
conditions following explicit owner approval.

Until those conditions are satisfied, the incumbent
framework remains applicable unless revoked.

Revocation alone does not revive an earlier revision.

If no framework remains effective, the owner may issue a
replacement under the adopted Hypotheses using the initial
issuance procedure established in the Mandate.

Previous revisions, their relationships, recorded histories
and historical interpretations remain preserved.

<!-- dreamdata:end
code: SEC-6
-->

<!-- dreamdata:end
code: DOC
-->