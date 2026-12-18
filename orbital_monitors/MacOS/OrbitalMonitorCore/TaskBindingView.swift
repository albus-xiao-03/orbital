import Foundation

/// Who wrote a dispatch's approved input into the PTY, as the launcher's write ledger records it.
public enum DeliveryMode: String, Codable, CaseIterable, Sendable {
  /// The launcher, once the terminal's readiness was positively established (plan R3 6.4, item 3).
  case automatic
  /// The operator's Deliver, the one recovery when readiness is inconclusive. It writes the exact
  /// approved bytes once per dispatch, and only into a terminal shown to accept a conversation
  /// prompt with its input box empty (plan R3 D26).
  case manual
}

/// Stable error codes. A result's error code must belong to the result's status. A value a later
/// host adds is read as `OpenValue.unknown`.
public enum ErrorCode: String, Codable, CaseIterable, Sendable {
  case unauthorized
  case invalidRequest = "invalid_request"
  case payloadTooLarge = "payload_too_large"
  case serverBusy = "server_busy"
  case taskIDConflict = "task_id_conflict"
  case noEngagement = "no_engagement"
  case engagementExists = "engagement_exists"
  case engagementMismatch = "engagement_mismatch"
  case codexThreadMismatch = "codex_thread_mismatch"
  case attestationMissing = "attestation_missing"
  case noSelection = "no_selection"
  case staleSelection = "stale_selection"
  case selectionHeld = "selection_held"
  case transitionPending = "transition_pending"
  case authorityRevoked = "authority_revoked"
  case inputReservedPrefix = "input_reserved_prefix"
  case requestPending = "request_pending"
  case requestNotPending = "request_not_pending"
  case requestIDConflict = "request_id_conflict"
  case requestNotFound = "request_not_found"
  case sessionNotFound = "session_not_found"
  case transitionNotFound = "transition_not_found"
  case holdNotFound = "hold_not_found"
  case decisionUnsupported = "decision_unsupported"
  case decisionInvalid = "decision_invalid"
  case decisionMismatch = "decision_mismatch"
  case decisionSignatureInvalid = "decision_signature_invalid"
  case decisionExpired = "decision_expired"
  case staleDecision = "stale_decision"
  case epochSuperseded = "epoch_superseded"
  case cutoffPassed = "cutoff_passed"
  case deadlinePassed = "deadline_passed"
  case extensionPending = "extension_pending"
  case storageUnavailable = "storage_unavailable"
  case executorUnreachable = "executor_unreachable"
  case launcherUnreachable = "launcher_unreachable"
  case relayUnreachable = "relay_unreachable"
  case releaseGateUnqualified = "release_gate_unqualified"
  case timeBoundUnavailable = "time_bound_unavailable"
  case credentialNotSubscription = "credential_not_subscription"
  case dispatchConsumed = "dispatch_consumed"
  case capabilityMissing = "capability_missing"
  case skillInstallationConflict = "skill_installation_conflict"
  case eventIDConflict = "event_id_conflict"
  case replyIDConflict = "reply_id_conflict"
  case rateLimited = "rate_limited"
  case progressQuotaExhausted = "progress_quota_exhausted"
  case questionQuotaExhausted = "question_quota_exhausted"
  case blockerQuotaExhausted = "blocker_quota_exhausted"
  case handoffQuotaExhausted = "handoff_quota_exhausted"
  case statementQuotaExhausted = "statement_quota_exhausted"
  case tooManyWaiters = "too_many_waiters"
  case capabilityInvalid = "capability_invalid"
  case capabilityExpired = "capability_expired"
  case wrongTask = "wrong_task"
  case wrongTurn = "wrong_turn"
  case cursorExpired = "cursor_expired"
  case taskSettled = "task_settled"
  case followUpNotSettled = "follow_up_not_settled"
  case questionAnswered = "question_answered"
  case replyOutcomeUnknown = "reply_outcome_unknown"
  case questionNotFound = "question_not_found"
  case replyNotFound = "reply_not_found"
  case payloadContainsCredential = "payload_contains_credential"
  case resendMismatch = "resend_mismatch"
  case resendStale = "resend_stale"
  case threadChangeRefused = "thread_change_refused"
  case staleRequest = "stale_request"
  case stalePending = "stale_pending"
  case connectionFailed = "connection_failed"
  case connectionInterrupted = "connection_interrupted"
  case requestTimeout = "request_timeout"
  case gatewayError = "gateway_error"
  case networkPolicyBlocked = "network_policy_blocked"
  case unverifiedAuthRejection = "unverified_auth_rejection"
  case responseUnverified = "response_unverified"
  case invalidResponse = "invalid_response"
  case unknownTask = "unknown_task"
  case serverError = "server_error"
  case outcomeUnknown = "outcome_unknown"
  case claudeError = "claude_error"
  case executorFailed = "executor_failed"
  case executorUnavailable = "executor_unavailable"
  case invalidExecutorOutput = "invalid_executor_output"
  case executionCancelled = "execution_cancelled"
  case internalError = "internal_error"
  case sessionUnavailable = "session_unavailable"
  case sessionMismatch = "session_mismatch"
  case notStarted = "not_started"
  case executionInterrupted = "execution_interrupted"
  case contextChanged = "context_changed"
  case contextShadowed = "context_shadowed"
  case contextChangedAfterRelease = "context_changed_after_release"
  case historyMismatch = "history_mismatch"
  case sessionChangeUnauthorized = "session_change_unauthorized"
  case configChanged = "config_changed"
  case timeBoundLost = "time_bound_lost"
  case skillFilesChanged = "skill_files_changed"
  case executionTimeout = "execution_timeout"
  case waitDeadlineReached = "wait_deadline_reached"
  case terminalUnavailable = "terminal_unavailable"
  case terminalNotReady = "terminal_not_ready"
  case humanInControl = "human_in_control"
  case staleFence = "stale_fence"
  case staleTurn = "stale_turn"
  case briefNotDeliverable = "brief_not_deliverable"
  case briefTooLargeForTerminal = "brief_too_large_for_terminal"
  case activationAborted = "activation_aborted"
  case operatorInterrupted = "operator_interrupted"
  case promptNotDelivered = "prompt_not_delivered"
  case promptNotAccepted = "prompt_not_accepted"
}

/// How the outcome of a dispatched task was established. A value a later host adds is read as
/// `OpenValue.unknown`.
public enum OutcomeClass: String, Codable, CaseIterable, Sendable {
  /// R1's success rule on the final `result`, which names the target.
  case succeeded
  /// The process was reaped and Claude Code reported failure, could not start or reported another
  /// session; or the launcher record shows the prompt's bytes never handed over (or, on a mode
  /// qualified by its fail-closed gate, never released).
  case confirmedFailure = "confirmed_failure"
  /// The deadline was reached, the tree terminated and its exit confirmed.
  case timedOut = "timed_out"
  /// The process is confirmed gone but its result was not captured.
  case confirmedExit = "confirmed_exit"
  /// Nothing establishes the outcome; a hold is opened.
  case unknown
}

/// What one enforcement point recorded for a deadline: its points with [L, U] bounds.
public struct EndpointEnforcement: Codable, Hashable, Sendable {
  public let state: OpenValue<EnforcementState>
  @Nullable public var deadlineAt: Date?
  public let points: [String: BoundedInstant]
  @Nullable public var latenessNs: Int?
  @Nullable public var cause: String?
  @Nullable public var evidence: String?

  enum CodingKeys: String, CodingKey {
    case state
    case deadlineAt = "deadline_at"
    case points
    case latenessNs = "lateness_ns"
    case cause
    case evidence
  }
}

/// One endpoint's enforcement of a deadline (section 6.6). A value a later host adds is read as
/// `OpenValue.unknown`.
public enum EnforcementState: String, Codable, CaseIterable, Sendable {
  case pending
  case onTime = "on_time"
  case freezeLate = "freeze_late"
  case cutoffBreach = "cutoff_breach"
  case unknown
}

/// The termination of a task's tree, apart from its settlement (R1a section 8.2), in the record's
/// form (R2 section 6.5).
public struct Termination: Codable, Hashable, Sendable {
  public let state: OpenValue<TerminationState>
  /// When the state was established: set for `verified`, allowed for `unverified`, never for
  /// `pending`.
  @Nullable public var at: Date?
  public let leftoversEnded: Int
  /// Each side's termination (`claude`, `tools`) from R3; null in R2.
  @Nullable public var sides: [String: JSONValue]?

  enum CodingKeys: String, CodingKey {
    case state
    case at
    case leftoversEnded = "leftovers_ended"
    case sides
  }
}

/// The states a delegated task can be reported in. A value a later host adds is read as
/// `OpenValue.unknown`.
public enum TaskStatus: String, Codable, CaseIterable, Sendable {
  /// At the server's last report the process was executing; it may have finished since.
  case running
  /// The process exited with status 0 and itself reported success. This is Claude Code's own
  /// report, not a check that the delegated objective was achieved.
  case succeeded
  /// The process ended without reporting success, could not be started, or the bridge failed while
  /// running it; in every case it is no longer running.
  case failed
  /// The process was still running at its execution deadline and the server terminated it and
  /// confirmed that it exited.
  case timedOut = "timed_out"
  /// No authoritative answer was obtained; the outcome is unknown.
  case communicationError = "communication_error"
  /// The request was refused before execution.
  case rejected
}

/// A task's termination, kept apart from its settlement and its reporting state. A value a later
/// host adds is read as `OpenValue.unknown`.
public enum TerminationState: String, Codable, CaseIterable, Sendable {
  /// Some process of the task's tree may still run; the slot stays held.
  case pending
  /// Every process of the tree is confirmed ended; only this releases the slot.
  case verified
  /// Bounded termination could not confirm it (`leftover_running`).
  case unverified
}

/// A recorded point with its bounds [L, U] on the host's clock (the six recorded points).
public struct BoundedInstant: Codable, Hashable, Sendable {
  public let lowerNs: Int
  public let upperNs: Int

  enum CodingKeys: String, CodingKey {
    case lowerNs = "lower_ns"
    case upperNs = "upper_ns"
  }
}

/// The launcher's evidence cases for a delegated turn, each from its own source (plan R3 6.4, item
/// 5). None implies another. A value a later host adds is read as `OpenValue.unknown`.
public enum EvidenceCase: String, Codable, CaseIterable, Sendable {
  /// The bytes the PTY accepted, and whether the submit key was written.
  case inputAttempted = "input_attempted"
  /// A provider-originated response to the delivered prompt.
  case exactRequestAdmitted = "exact_request_admitted"
  /// A positive record that the prompt never left.
  case refused
  /// The operator's interrupt key, then the turn's end.
  case interrupted
  /// A verified provider error with no response.
  case providerError = "provider_error"
  /// The model side ended (`Stop`, no subagent, the idle prompt).
  case completedModelSide = "completed_model_side"
  /// No process of the turn's commands, and no server it used, runs.
  case toolEffectsCeased = "tool_effects_ceased"
  /// The records are unreadable or inconclusive.
  case uncertain
  /// The process record's boot id differs from the current one.
  case postReboot = "post_reboot"
}

/// Whether the bound terminal's readiness is positively established, and if not, why (plan R3 6.4,
/// item 3).
public struct Readiness: Codable, Hashable, Sendable {
  public let ready: Bool
  @Nullable public var why: String?
}

/// How the task's input reached its terminal, and what is known of its delivery to the provider
/// (plan R3 6.4, 6.6).
public struct DeliveryView: Codable, Hashable, Sendable {
  @Nullable public var mode: DeliveryMode?
  @Nullable public var deliveredBytes: Int?
  @Nullable public var totalBytes: Int?
  @Nullable public var submitted: Bool?
  @Nullable public var outcome: OpenValue<DeliveryOutcome>?

  enum CodingKeys: String, CodingKey {
    case mode
    case deliveredBytes = "delivered_bytes"
    case totalBytes = "total_bytes"
    case submitted
    case outcome
  }
}

/// One evidence case recorded for the task's turn: when, from which source, and the durable id that
/// names it there (plan R3 6.4, item 5).
public struct EvidenceItem: Codable, Hashable, Sendable {
  public let `case`: OpenValue<EvidenceCase>
  public let at: Date
  public let source: String
  public let durableID: String

  enum CodingKeys: String, CodingKey {
    case `case`
    case at
    case source
    case durableID = "durable_id"
  }
}

/// A turn's result as the host retained it (plan R3 6.4, "A result shown after a reconnect or a
/// restore").
public struct ResultView: Codable, Hashable, Sendable {
  @Nullable public var text: String?
  @Nullable public var sha256: String?
  public let resultLost: Bool

  enum CodingKeys: String, CodingKey {
    case text
    case sha256
    case resultLost = "result_lost"
  }
}

/// A task in the snapshot's `bindings` and in `binding` status items.
public struct TaskBindingView: Codable, Hashable, Sendable {
  public let taskID: String
  public let claudeSessionID: String
  public let selectionRevision: Int
  public let executionMode: ExecutionMode
  public let status: OpenValue<TaskStatus>
  @Nullable public var errorCode: OpenValue<ErrorCode>?
  @Nullable public var outcomeClass: OpenValue<OutcomeClass>?
  @Nullable public var reason: String?
  @Nullable public var terminalID: String?
  @Nullable public var process: ProcessIncarnation?
  @Nullable public var transcriptOffset: Int?
  @Nullable public var writerGeneration: Int?
  @Nullable public var worktree: String?
  @Nullable public var gitDir: String?
  @Nullable public var indexPath: String?
  @Nullable public var readiness: Readiness?
  public let delivery: DeliveryView
  @Nullable public var processExited: Bool?
  @Nullable public var deadlineAt: Date?
  public let enforcement: [String: EndpointEnforcement]
  public let deadlineExtensions: [DeadlineExtension]
  public let termination: Termination
  public let evidence: [EvidenceItem]
  @Nullable public var result: ResultView?
  @Nullable public var stopRequestID: String?

  enum CodingKeys: String, CodingKey {
    case taskID = "task_id"
    case claudeSessionID = "claude_session_id"
    case selectionRevision = "selection_revision"
    case executionMode = "execution_mode"
    case status
    case errorCode = "error_code"
    case outcomeClass = "outcome_class"
    case reason
    case terminalID = "terminal_id"
    case process
    case transcriptOffset = "transcript_offset"
    case writerGeneration = "writer_generation"
    case worktree
    case gitDir = "git_dir"
    case indexPath = "index_path"
    case readiness
    case delivery
    case processExited = "process_exited"
    case deadlineAt = "deadline_at"
    case enforcement
    case deadlineExtensions = "deadline_extensions"
    case termination
    case evidence
    case result
    case stopRequestID = "stop_request_id"
  }
}
