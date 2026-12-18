import Foundation

/// The delivery fact of a released (or withheld) prompt, from evidence only. A value a later host
/// adds is read as `OpenValue.unknown`.
public enum DeliveryOutcome: String, Codable, CaseIterable, Sendable {
  /// A positive record of prevention: the launcher never handed the bytes over, or, on a mode
  /// qualified by its fail-closed evidence, its gate refused them or none was released before the
  /// dispatch closed.
  case notReleased = "not_released"
  /// The launcher recorded a provider-originated response start (D26).
  case admitted
  /// The provider answered with a verified error and no response.
  case providerError = "provider_error"
  /// Delivery was possible and nothing establishes it; never inferred from silence, an empty
  /// response, an exit or elapsed time, and never replayed.
  case unknown
}

/// The transition's target process, kept apart from the selection and the delivery. A value a later
/// host adds is read as `OpenValue.unknown`.
public enum TargetProcess: String, Codable, CaseIterable, Sendable {
  case notStarted = "not_started"
  case running
  case frozen
  case exitConfirmed = "exit_confirmed"
  case exitUnknown = "exit_unknown"
}

/// How far a Stop has gone on one side.
public enum StopStage: String, Codable, CaseIterable, Sendable {
  /// The host committed the command (plan R3 6.10).
  case ordered
  /// The side recorded the Stop's intent, before any signal.
  case accepted
  /// The terminal's writer is none, so no input reaches the PTY from anyone until the termination
  /// ends and the operator acts.
  case inputFenced = "input_fenced"
  /// The first signal was delivered, as each `kill` call's result records it: SIGTERM to the Claude
  /// process and to the turn's tool trees, then, after 5 s, the cgroup kill and SIGKILL to every
  /// process of those trees.
  case signalDelivered = "signal_delivered"
  /// The Claude process's cgroup is empty, and every tool process of the turn was reaped.
  case exitConfirmed = "exit_confirmed"
  /// Signals were delivered but no exit can be confirmed (a process in uninterruptible sleep, for
  /// example). A `leftover_running` hold is opened, and input stays fenced.
  case exitUnknown = "exit_unknown"
}

/// One `extend_deadline` decision applied to a task, with each side's facts apart.
public struct DeadlineExtension: Codable, Hashable, Sendable {
  public let decisionID: String
  public let deadlineSeen: Date
  public let newDeadline: Date
  public let outcome: OpenValue<ExtensionOutcome>
  public let recordedAt: Date
  @Nullable public var reason: String?
  @Nullable public var launcherDeadline: Date?
  @Nullable public var workerDeadline: Date?
  @Nullable public var launcherExit: String?
  @Nullable public var workerExit: String?

  enum CodingKeys: String, CodingKey {
    case decisionID = "decision_id"
    case deadlineSeen = "deadline_seen"
    case newDeadline = "new_deadline"
    case outcome
    case recordedAt = "recorded_at"
    case reason
    case launcherDeadline = "launcher_deadline"
    case workerDeadline = "worker_deadline"
    case launcherExit = "launcher_exit"
    case workerExit = "worker_exit"
  }
}

/// An extension's one authoritative outcome, the launcher's record (D30). A value a later host adds
/// is read as `OpenValue.unknown`.
public enum ExtensionOutcome: String, Codable, CaseIterable, Sendable {
  case sent
  case applied
  case refused
  case notPropagated = "not_propagated"
}

/// The reply to a Stop: what is true now, mapped onto the command's states (plan R3 6.10).
public enum TerminalStopOutcome: String, Codable, CaseIterable, Sendable {
  /// The Stop is committed, its intent recorded or its first signal delivered, and an exit is not
  /// yet confirmed on both sides.
  case stopPending = "stop_pending"
  /// Both sides' exits are confirmed (`exit_confirmed`).
  case stopped
  /// The targeted turn had already ended. The host refused the Stop as `denied: stale_turn`, or the
  /// launcher as `not_applied: target_ended`.
  case alreadyFinished = "already_finished"
  /// Signals were delivered, and an exit cannot be confirmed.
  case exitUnknown = "exit_unknown"
  /// The Stop's application is unknown (`application_unknown`); the host asks the endpoint for the
  /// outcome by the request id.
  case unknown
}

/// A command's state (plan R3 6.10): `queued` (the host recorded it), `denied` (refused before
/// commitment), `committed` (the host's irrevocable decision), then at the endpoint `applied`,
/// `not_applied` or `application_unknown`. States only move forward; an unknown application is
/// settled by the outcome query.
public enum CommandState: String, Codable, CaseIterable, Sendable {
  case queued
  case denied
  case committed
  case applied
  case notApplied = "not_applied"
  case applicationUnknown = "application_unknown"
}

/// Where a command is applied: the host itself, the launcher, the exec service or the relay, each
/// recording its outcome under the command's request id. A value a later host adds is read as
/// `OpenValue.unknown`.
public enum Endpoint: String, Codable, CaseIterable, Sendable {
  case host
  case launcher
  case executor
  case relay
}

/// What is known of a side's exit: `confirmed` (the Claude process's cgroup is empty; the exec
/// service reaped every tool process), or `unknown` (signals were delivered but no exit can be
/// confirmed; `leftover_running` holds). A value a later host adds is read as `OpenValue.unknown`.
public enum SideExit: String, Codable, CaseIterable, Sendable {
  case confirmed
  case unknown
}

/// What ended a side's processes, by the evidence: `stop` (after the Stop's recorded intent and
/// delivered first signal), `own_exit` (before any signal: the Stop is then `not_applied:
/// target_ended`), or `unknown` (a crash left no record of which action ended them: "stopped by:
/// unknown"). A value a later host adds is read as `OpenValue.unknown`.
public enum ExitCause: String, Codable, CaseIterable, Sendable {
  case stop
  case ownExit = "own_exit"
  case unknown
}

/// The relay's record of a command: `intended` until its effect is known, then once `applied`,
/// `not_applied` or `application_unknown`.
public enum RelayCommandState: String, Codable, CaseIterable, Sendable {
  case intended
  case applied
  case notApplied = "not_applied"
  case applicationUnknown = "application_unknown"
}

/// A state the command reached, when, and its reason.
public struct HistoryEntry: Codable, Hashable, Sendable {
  public let state: CommandState
  public let at: Date
  @Nullable public var reason: String?
}

/// The host's commitment: the action, the digest of its payload and the target fence it binds
/// (`nil` for a command without a fence), and when.
public struct Commitment: Codable, Hashable, Sendable {
  public let action: String
  public let payloadSHA256: String
  @Nullable public var fence: Fence?
  public let at: Date

  enum CodingKeys: String, CodingKey {
    case action
    case payloadSHA256 = "payload_sha256"
    case fence
    case at
  }
}

/// A Stop stage a side reached, and when.
public struct StageMark: Codable, Hashable, Sendable {
  public let stage: StopStage
  public let at: Date
}

/// One side of a Stop: the Claude process (the launcher) or the turn's tools (the exec service),
/// each with its own stage.
public struct StopSide: Codable, Hashable, Sendable {
  @Nullable public var stage: StopStage?
  public let stages: [StageMark]
  @Nullable public var intentAt: Date?
  @Nullable public var firstSignalAt: Date?
  @Nullable public var exit: OpenValue<SideExit>?
  @Nullable public var exitAt: Date?
  @Nullable public var cause: OpenValue<ExitCause>?

  enum CodingKeys: String, CodingKey {
    case stage
    case stages
    case intentAt = "intent_at"
    case firstSignalAt = "first_signal_at"
    case exit
    case exitAt = "exit_at"
    case cause
  }
}

/// A Stop's two sides: the Claude process and the processes of its tools.
public struct StopSides: Codable, Hashable, Sendable {
  public let claude: StopSide
  public let tools: StopSide
}

/// A Stop's outcome: the reply, which reports what is true now, the target it was bound to, and
/// each side's stages and exit.
public struct StopView: Codable, Hashable, Sendable {
  public let reply: TerminalStopOutcome
  public let target: StopTarget
  public let sides: StopSides
}

/// The selection an aborted activation leaves: its Claude session and revision.
public struct AbortSelection: Codable, Hashable, Sendable {
  public let claudeSessionID: String
  public let revision: Int

  enum CodingKeys: String, CodingKey {
    case claudeSessionID = "claude_session_id"
    case revision
  }
}

/// Abort activation's three outcomes, kept apart: the selection (session and revision) it left, B's
/// process and the first prompt's delivery.
public struct AbortView: Codable, Hashable, Sendable {
  public let selection: AbortSelection
  public let bProcess: OpenValue<TargetProcess>
  public let firstPrompt: OpenValue<DeliveryOutcome>

  enum CodingKeys: String, CodingKey {
    case selection
    case bProcess = "b_process"
    case firstPrompt = "first_prompt"
  }
}

/// A delivery's bytes: delivered N of M, discarded M - N, and whether the submit key was written,
/// which happens only after every byte. No byte is reported delivered that the PTY did not accept.
public struct DeliveryCounts: Codable, Hashable, Sendable {
  public let deliveredBytes: Int
  public let totalBytes: Int
  public let discardedBytes: Int
  public let submitted: Bool

  enum CodingKeys: String, CodingKey {
    case deliveredBytes = "delivered_bytes"
    case totalBytes = "total_bytes"
    case discardedBytes = "discarded_bytes"
    case submitted
  }
}

/// A queued Codex write discarded when you took control or released the writer: its request id and
/// its size.
public struct DiscardedWrite: Codable, Hashable, Sendable {
  public let requestID: String
  public let bytes: Int

  enum CodingKeys: String, CodingKey {
    case requestID = "request_id"
    case bytes
  }
}

/// The relay's record of the command, as its outcome query answers it.
public struct RelayOutcome: Codable, Hashable, Sendable {
  public let outcome: RelayCommandState
  @Nullable public var reason: String?
  @Nullable public var result: [String: JSONValue]?
}

/// A decision document as the host rendered it, for the app to show from its bytes and sign: the
/// exact bytes and their SHA-256.
public struct DecisionDocumentView: Codable, Hashable, Sendable {
  public let data: Data
  public let sha256: String
}

/// The reply of `POST /m1/commands` and `GET /m1/commands/<request_id>`, and the `command` status
/// item.
public struct CommandOutcome: Codable, Hashable, Sendable {
  public let requestID: String
  public let command: CommandName
  public let state: CommandState
  @Nullable public var reason: String?
  public let history: [HistoryEntry]
  public let endpoint: OpenValue<Endpoint>
  @Nullable public var committed: Commitment?
  @Nullable public var stop: StopView?
  @Nullable public var abort: AbortView?
  @Nullable public var `extension`: DeadlineExtension?
  @Nullable public var delivery: DeliveryCounts?
  @Nullable public var refusedBytes: Int?
  public let discardedWrites: [DiscardedWrite]
  @Nullable public var relay: RelayOutcome?
  @Nullable public var turnID: String?
  @Nullable public var document: DecisionDocumentView?

  enum CodingKeys: String, CodingKey {
    case requestID = "request_id"
    case command
    case state
    case reason
    case history
    case endpoint
    case committed
    case stop
    case abort
    case `extension`
    case delivery
    case refusedBytes = "refused_bytes"
    case discardedWrites = "discarded_writes"
    case relay
    case turnID = "turn_id"
    case document
  }
}
