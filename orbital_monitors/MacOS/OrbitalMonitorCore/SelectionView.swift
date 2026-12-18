import Foundation

/// Why work is held. Every hold blocks new work on the selection until it is released. A value a
/// later host adds is read as `OpenValue.unknown`.
public enum HoldKind: String, Codable, CaseIterable, Sendable {
  /// A dispatched task's outcome cannot be established.
  case outcomeUnknown = "outcome_unknown"
  /// A transition's first prompt was released (or handed over) and neither admission nor failure is
  /// recorded.
  case activationUncertain = "activation_uncertain"
  /// A process of a dispatch the host considers ended is still live.
  case orphanRunning = "orphan_running"
  /// A process left by a task's root could not be confirmed gone.
  case leftoverRunning = "leftover_running"
  /// Whether the launcher opened a dispatch is unknown.
  case dispatchOpenUnknown = "dispatch_open_unknown"
  /// A record's instance changed, its sequence went backwards, a recorded decision no longer
  /// verifies, or a restore was detected.
  case integrityFailure = "integrity_failure"
  /// The worker sandbox does not hold the supported profile (a `foreign_run`, section 8.5).
  case profileViolation = "profile_violation"
  /// A's drain hold (D33), released only on its evidence.
  case drainPending = "drain_pending"
  /// Claude Code's configuration changed during a session.
  case configChanged = "config_changed"
  case deliveryUnconfirmed = "delivery_unconfirmed"
}

/// An open or released hold (R1a section 8.6; A's drain hold, D33).
public struct RecoveryHold: Codable, Hashable, Sendable {
  public let holdID: String
  public let kind: OpenValue<HoldKind>
  public let openedAt: Date
  public let detail: String
  @Nullable public var engagementID: String?
  @Nullable public var taskID: String?
  @Nullable public var dispatchID: String?
  @Nullable public var transitionID: String?
  @Nullable public var drainID: String?
  @Nullable public var sessionID: String?
  @Nullable public var releasedAt: Date?
  @Nullable public var resolution: String?
  @Nullable public var releaseEvidence: String?
  @Nullable public var releasedByDecisionID: String?

  enum CodingKeys: String, CodingKey {
    case holdID = "hold_id"
    case kind
    case openedAt = "opened_at"
    case detail
    case engagementID = "engagement_id"
    case taskID = "task_id"
    case dispatchID = "dispatch_id"
    case transitionID = "transition_id"
    case drainID = "drain_id"
    case sessionID = "session_id"
    case releasedAt = "released_at"
    case resolution
    case releaseEvidence = "release_evidence"
    case releasedByDecisionID = "released_by_decision_id"
  }
}

/// A session request's kind: a fresh session for independent work, or a switch. A value a later
/// host adds is read as `OpenValue.unknown`.
public enum RequestKind: String, Codable, CaseIterable, Sendable {
  case createAndSelect = "create_and_select"
  case `switch`
}

/// `pending` -> `approved` (deferred or activating) -> `applied` | `failed`; or `denied`,
/// `expired`, `stale`, `withdrawn`, `cancelled`, `cutoff_passed`. A value a later host adds is read
/// as `OpenValue.unknown`.
public enum SessionRequestState: String, Codable, CaseIterable, Sendable {
  case pending
  case approved
  case applied
  case failed
  case denied
  case expired
  case stale
  case withdrawn
  case cancelled
  case cutoffPassed = "cutoff_passed"
  case unknown
}

/// The selected session, its revision and when that revision committed.
public struct SelectionPointer: Codable, Hashable, Sendable {
  public let claudeSessionID: String
  public let revision: Int
  public let committedAt: Date

  enum CodingKeys: String, CodingKey {
    case claudeSessionID = "claude_session_id"
    case revision
    case committedAt = "committed_at"
  }
}

/// The working state, the task it concerns and since when (section 6.2).
public struct WorkingSummary: Codable, Hashable, Sendable {
  public let state: OpenValue<WorkingState>
  public let since: Date
  @Nullable public var taskID: String?
  @Nullable public var reason: String?
  public let leftoverPids: [Int]

  enum CodingKeys: String, CodingKey {
    case state
    case since
    case taskID = "task_id"
    case reason
    case leftoverPids = "leftover_pids"
  }
}

/// Why a transition closed without committing (R1a sections 6.6 and 8.4). A value a later host adds
/// is read as `OpenValue.unknown`.
public enum TransitionClosure: String, Codable, CaseIterable, Sendable {
  case denied
  case withdrawn
  case cancelled
  case superseded
  case expired
  case cutoffPassed = "cutoff_passed"
  case stale
  case releaseGateUnqualified = "release_gate_unqualified"
  case sessionUnavailable = "session_unavailable"
  case historyMismatch = "history_mismatch"
  case aborted
  case failed
  case discarded
  case unknown
}

/// The events a transition X reaches, in their order, and its final events. A value a later host
/// adds is read as `OpenValue.unknown`.
public enum TransitionEvent: String, Codable, CaseIterable, Sendable {
  case decisionVerified = "decision_verified"
  case drainAuthorized = "drain_authorized"
  case sourceEnded = "source_ended"
  case dispatchOpened = "dispatch_opened"
  case admitted
  case committed
  case uncertain
  case closed
}

/// The kind of an approved transition. A value a later host adds is read as `OpenValue.unknown`.
public enum TransitionKind: String, Codable, CaseIterable, Sendable {
  /// `initial_create` / `initial_select`: the first selection of an engagement, by a fresh session
  /// or by adopting an existing conversation.
  case initialCreate = "initial_create"
  case initialSelect = "initial_select"
  /// A fresh session replaces the selection (Codex's create-and-select, or a creation you
  /// initiate).
  case create
  /// Another retained session ORBITAL ran is selected.
  case `switch`
  /// A switch back to a session selected earlier in the engagement.
  case `return`
  /// A conversation ORBITAL did not run, selected while one is already selected.
  case adopt
}

/// What the selected session is doing, kept by the host service. A value a later host adds is read
/// as `OpenValue.unknown`.
public enum WorkingState: String, Codable, CaseIterable, Sendable {
  case unbound
  case idle
  case working
  case draining
  case activating
  case transitionPending = "transition_pending"
  case held
}

/// Where a switch's activation stands: the rows of plan R3 6.5's activation table. A value a later
/// host adds is read as `OpenValue.unknown`.
public enum ActivationState: String, Codable, CaseIterable, Sendable {
  /// The signature was received; waiting for quiescence and capacity.
  case waiting
  /// A's end was authorized and A is ending.
  case aEnding = "a_ending"
  /// A ended and the switch closed before B started.
  case closedBeforeB = "closed_before_b"
  /// A host restart superseded the switch before B's dispatch.
  case superseded
  /// B's dispatch is open and B is starting.
  case bStarting = "b_starting"
  /// B runs but is not ready.
  case bNotReady = "b_not_ready"
  /// B's first prompt was released, with no admission yet.
  case promptReleased = "prompt_released"
  /// B was admitted and the revision committed.
  case committed
  /// A start-up failure, a gate refusal or a verified provider error.
  case failed
  /// `aborted_before_release`, `aborted_after_release`: Abort activation won, before or after the
  /// first prompt's release.
  case abortedBeforeRelease = "aborted_before_release"
  case abortedAfterRelease = "aborted_after_release"
  /// The admission is ambiguous until reconciliation.
  case uncertain
}

/// The open engagement as the selection record publishes it, with its execution mode (plan R3 D9):
/// `headless` until the operator switches interactive mode on.
public struct EngagementView: Codable, Hashable, Sendable {
  public let engagementID: String
  public let mode: EngagementMode
  @Nullable public var codexThreadID: String?
  public let workdir: String
  @Nullable public var label: String?
  public let createdAt: Date
  @Nullable public var closedAt: Date?
  public let executionMode: ExecutionMode

  enum CodingKeys: String, CodingKey {
    case engagementID = "engagement_id"
    case mode
    case codexThreadID = "codex_thread_id"
    case workdir
    case label
    case createdAt = "created_at"
    case closedAt = "closed_at"
    case executionMode = "execution_mode"
  }
}

/// The open session request, as the selection record publishes it: every field but the brief's
/// text, which the decision document carries in full (plan R3 6.5).
public struct PendingRequestView: Codable, Hashable, Sendable {
  public let requestID: String
  public let engagementID: String
  @Nullable public var threadHint: String?
  @Nullable public var attestationID: String?
  public let kind: OpenValue<RequestKind>
  public let purpose: String
  @Nullable public var targetSessionID: String?
  public let briefSHA256: String
  public let briefBytes: Int
  public let firstTaskID: String
  public let executionTimeoutSeconds: Int
  @Nullable public var expectedSessionID: String?
  public let expectedSelectionRevision: Int
  public let state: OpenValue<SessionRequestState>
  public let createdAt: Date
  public let requestExpiresAt: Date
  @Nullable public var contentDigest: String?
  @Nullable public var newSessionID: String?
  @Nullable public var transitionID: String?
  @Nullable public var decisionID: String?
  @Nullable public var appliedRevision: Int?
  @Nullable public var closedReason: String?
  public let supersededDecisionIDs: [String]
  public let earlierTransitionIDs: [String]

  enum CodingKeys: String, CodingKey {
    case requestID = "request_id"
    case engagementID = "engagement_id"
    case threadHint = "thread_hint"
    case attestationID = "attestation_id"
    case kind
    case purpose
    case targetSessionID = "target_session_id"
    case briefSHA256 = "brief_sha256"
    case briefBytes = "brief_bytes"
    case firstTaskID = "first_task_id"
    case executionTimeoutSeconds = "execution_timeout_seconds"
    case expectedSessionID = "expected_session_id"
    case expectedSelectionRevision = "expected_selection_revision"
    case state
    case createdAt = "created_at"
    case requestExpiresAt = "request_expires_at"
    case contentDigest = "content_digest"
    case newSessionID = "new_session_id"
    case transitionID = "transition_id"
    case decisionID = "decision_id"
    case appliedRevision = "applied_revision"
    case closedReason = "closed_reason"
    case supersededDecisionIDs = "superseded_decision_ids"
    case earlierTransitionIDs = "earlier_transition_ids"
  }
}

/// The last closed transition, as the selection record summarizes it.
public struct TransitionSummaryView: Codable, Hashable, Sendable {
  public let transitionID: String
  public let kind: OpenValue<TransitionKind>
  public let event: OpenValue<TransitionEvent>
  @Nullable public var closure: OpenValue<TransitionClosure>?
  @Nullable public var fromSessionID: String?
  @Nullable public var toSessionID: String?
  @Nullable public var revision: Int?
  @Nullable public var committedAt: Date?
  public let updatedAt: Date

  enum CodingKeys: String, CodingKey {
    case transitionID = "transition_id"
    case kind
    case event
    case closure
    case fromSessionID = "from_session_id"
    case toSessionID = "to_session_id"
    case revision
    case committedAt = "committed_at"
    case updatedAt = "updated_at"
  }
}

/// The open transition and the event it reached.
public struct TransitionMarkerView: Codable, Hashable, Sendable {
  public let transitionID: String
  public let event: OpenValue<TransitionEvent>
  @Nullable public var updatedAt: Date?

  enum CodingKeys: String, CodingKey {
    case transitionID = "transition_id"
    case event
    case updatedAt = "updated_at"
  }
}

/// The last transition, when it closed as a failed activation: its id, closure and time.
public struct ActivationFailureView: Codable, Hashable, Sendable {
  public let transitionID: String
  @Nullable public var closure: OpenValue<TransitionClosure>?
  public let at: Date

  enum CodingKeys: String, CodingKey {
    case transitionID = "transition_id"
    case closure
    case at
  }
}

/// Whether a store can be written, as its last write found it (R1a section 8.6, disk pressure):
/// `since` (its first failed write) and `detail` (the last one) are set exactly while it cannot be.
/// The host's own store, the launcher's and the executor's each have one.
public struct StoreConditionView: Codable, Hashable, Sendable {
  public let writable: Bool
  @Nullable public var since: Date?
  @Nullable public var detail: String?
}

/// The executor link: reachable, the executor's epoch, the last record sequence applied, and the
/// executor's store as it last said (`nil` until it said).
public struct ExecutorLinkView: Codable, Hashable, Sendable {
  public let reachable: Bool
  @Nullable public var epoch: String?
  public let lastAppliedSequence: Int
  @Nullable public var store: StoreConditionView?

  enum CodingKeys: String, CodingKey {
    case reachable
    case epoch
    case lastAppliedSequence = "last_applied_sequence"
    case store
  }
}

/// The launcher link as the selection record shows it: reachable, the launcher's instance, the
/// Claude Code version it reported, the dispatch that holds the slot, the gate refusals counted
/// since its start, and the launcher's store as it last said (`nil` until it said).
public struct LauncherLinkView: Codable, Hashable, Sendable {
  public let reachable: Bool
  @Nullable public var instance: String?
  @Nullable public var claudeCode: String?
  @Nullable public var openDispatch: String?
  public let gateRefusalsSinceStart: Int
  @Nullable public var store: StoreConditionView?

  enum CodingKeys: String, CodingKey {
    case reachable
    case instance
    case claudeCode = "claude_code"
    case openDispatch = "open_dispatch"
    case gateRefusalsSinceStart = "gate_refusals_since_start"
    case store
  }
}

/// Whether the host reaches the relay.
public struct EnforcementRelay: Codable, Hashable, Sendable {
  public let reachable: Bool
}

/// The host's own store: its physical reading, or `nil` before one is made, and whether it can be
/// written.
public struct EnforcementHost: Codable, Hashable, Sendable {
  @Nullable public var physical: [String: JSONValue]?
  public let store: StoreConditionView
}

/// The enforcement points as the selection record shows them: the launcher link, the relay link,
/// and the host's own store: as last measured against its bounds (R2 section 6.6), passed through
/// as the host reports it, and whether it can be written (R1a section 8.6).
public struct EnforcementView: Codable, Hashable, Sendable {
  public let launcher: LauncherLinkView
  public let relay: EnforcementRelay
  public let host: EnforcementHost
}

/// A switch's activation, row by row of plan R3 6.5's table.
public struct ActivationView: Codable, Hashable, Sendable {
  public let state: OpenValue<ActivationState>
  public let transitionID: String
  @Nullable public var aTerminalID: String?
  @Nullable public var bTerminalID: String?
  @Nullable public var firstPrompt: OpenValue<DeliveryOutcome>?
  @Nullable public var controlGeneration: Int?

  enum CodingKeys: String, CodingKey {
    case state
    case transitionID = "transition_id"
    case aTerminalID = "a_terminal_id"
    case bTerminalID = "b_terminal_id"
    case firstPrompt = "first_prompt"
    case controlGeneration = "control_generation"
  }
}

/// The snapshot's `selection` and the `selection` status item.
public struct SelectionView: Codable, Hashable, Sendable {
  public let asOf: Date
  public let authorizationEpoch: String
  public let working: WorkingSummary
  @Nullable public var engagement: EngagementView?
  @Nullable public var selection: SelectionPointer?
  @Nullable public var pendingRequest: PendingRequestView?
  public let holds: [RecoveryHold]
  @Nullable public var lastTransition: TransitionSummaryView?
  @Nullable public var transition: TransitionMarkerView?
  @Nullable public var lastActivationFailure: ActivationFailureView?
  public let executor: ExecutorLinkView
  public let enforcement: EnforcementView
  @Nullable public var activation: ActivationView?

  enum CodingKeys: String, CodingKey {
    case asOf = "as_of"
    case authorizationEpoch = "authorization_epoch"
    case working
    case engagement
    case selection
    case pendingRequest = "pending_request"
    case holds
    case lastTransition = "last_transition"
    case transition
    case lastActivationFailure = "last_activation_failure"
    case executor
    case enforcement
    case activation
  }
}
