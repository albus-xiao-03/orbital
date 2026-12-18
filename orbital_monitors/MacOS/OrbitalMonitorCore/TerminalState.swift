import Foundation

/// A's process as the authority to end it left it (section 8.4 step 3). A value a later host adds
/// is read as `OpenValue.unknown`.
public enum SourceProcess: String, Codable, CaseIterable, Sendable {
  case untouched
  case noneLive = "none_live"
  case ending
  case exitConfirmed = "exit_confirmed"
  case exitUnknown = "exit_unknown"
}

/// Who may write into a terminal (plan R3 6.6).
public enum WriterOwner: String, Codable, CaseIterable, Sendable {
  /// Codex, through the launcher's delivery; the operator watches.
  case codex
  /// The operator, who took control; Codex-originated input is refused.
  case human
  /// Nobody, after a Release, or while a Stop fences the terminal's input.
  case nobody = "none"
}

/// What a terminal is doing, shown beside its pane with `reason`. A value a later host adds is read
/// as `OpenValue.unknown`.
public enum TerminalStatus: String, Codable, CaseIterable, Sendable {
  /// The process is starting in its PTY.
  case starting
  /// The process runs, but its readiness is not positively established.
  case notReady = "not_ready"
  /// Idle, its input prompt empty.
  case ready
  /// A turn (a task's or the operator's) is in progress.
  case turnRunning = "turn_running"
  /// The launcher froze the process (a native session change, the deadline).
  case frozen
  /// The process speaks for another session than the selected one.
  case offSelection = "off_selection"
  /// The process is being ended (a switch, a Stop, the deadline).
  case ending
  /// The process exited.
  case ended
  /// No process can be shown or started now.
  case unavailable
  /// The PTY's owner no longer serves it.
  case detached
  /// The host lost its link to the PTY's owner.
  case connectionLost = "connection_lost"
  /// The PTY's process is gone and nothing replaced it yet.
  case noProcess = "no_process"
}

/// A Claude terminal's place in the selection (plan R3 6.5). A value a later host adds is read as
/// `OpenValue.unknown`.
public enum TerminalRole: String, Codable, CaseIterable, Sendable {
  /// The selected session's terminal, labelled "selected".
  case selected
  /// B's terminal during a switch, "activating — not yet selected".
  case activating
  /// A's terminal after a committed switch, its output kept.
  case history
  /// No part in the selection (the Codex terminal, for instance).
  case noRole = "none"
}

/// A's pane during and after an authorized switch (plan R3 6.5, step 2). A value a later host adds
/// is read as `OpenValue.unknown`.
public enum SwitchNote: String, Codable, CaseIterable, Sendable {
  /// A's process is ending for the switch, its exits shown per side as they are confirmed.
  case endingForSwitch = "ending_for_switch"
  /// A's process ended for the switch; this stays shown whatever happens to B.
  case endedForSwitch = "ended_for_switch"
}

/// What holds a terminal's slot after its turn: a tool process or an enrolled server. A value a
/// later host adds is read as `OpenValue.unknown`.
public enum HoldingKind: String, Codable, CaseIterable, Sendable {
  case tool
  case server
}

/// A terminal's writer record, the input arbiter's (plan R3 6.6).
public struct Writer: Codable, Hashable, Sendable {
  public let owner: WriterOwner
  public let generation: Int
  public let label: String
  public let since: Date
}

/// A switch's ended process, side by side: the Claude process (the launcher) and its turn's tools
/// (the exec service).
public struct SideExits: Codable, Hashable, Sendable {
  public let claude: OpenValue<SourceProcess>
  public let tools: OpenValue<SourceProcess>
}

/// A process that holds the terminal's slot after its turn (plan R3 6.4, D24): a tool process still
/// running, or an enrolled server, with the turn it served.
public struct HoldingProcess: Codable, Hashable, Sendable {
  public let pid: Int
  public let name: String
  public let kind: OpenValue<HoldingKind>
  @Nullable public var turnID: String?

  enum CodingKeys: String, CodingKey {
    case pid
    case name
    case kind
    case turnID = "turn_id"
  }
}

/// The commands the host offers for a terminal now, from the tables of plan R3 6.5 and 6.7, and the
/// kind of target a Stop offered here takes (set exactly when `claude.stop` is offered).
public struct Offers: Codable, Hashable, Sendable {
  public let commands: [CommandName]
  @Nullable public var stopTarget: StopTargetKind?

  enum CodingKeys: String, CodingKey {
    case commands
    case stopTarget = "stop_target"
  }
}

/// A terminal in the snapshot's `terminals` and in `terminal` status items.
public struct TerminalState: Codable, Hashable, Sendable {
  public let terminalID: String
  public let label: String
  public let agent: Agent
  @Nullable public var sandbox: String?
  @Nullable public var process: ProcessIncarnation?
  @Nullable public var claudeSessionID: String?
  @Nullable public var codexThreadID: String?
  public let writer: Writer
  @Nullable public var controlGeneration: Int?
  @Nullable public var taskID: String?
  @Nullable public var mode: ExecutionMode?
  public let status: OpenValue<TerminalStatus>
  @Nullable public var reason: String?
  public let role: OpenValue<TerminalRole>
  @Nullable public var transitionID: String?
  @Nullable public var switchNote: OpenValue<SwitchNote>?
  @Nullable public var exits: SideExits?
  public let holding: [HoldingProcess]
  @Nullable public var releaseQualified: Bool?
  public let rows: Int
  public let cols: Int
  public let earliestOffset: Int
  public let nextOffset: Int
  public let offers: Offers

  enum CodingKeys: String, CodingKey {
    case terminalID = "terminal_id"
    case label
    case agent
    case sandbox
    case process
    case claudeSessionID = "claude_session_id"
    case codexThreadID = "codex_thread_id"
    case writer
    case controlGeneration = "control_generation"
    case taskID = "task_id"
    case mode
    case status
    case reason
    case role
    case transitionID = "transition_id"
    case switchNote = "switch_note"
    case exits
    case holding
    case releaseQualified = "release_qualified"
    case rows
    case cols
    case earliestOffset = "earliest_offset"
    case nextOffset = "next_offset"
    case offers
  }
}
