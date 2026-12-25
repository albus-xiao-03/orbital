import Foundation

/// `approve` authorizes exactly what the document states; `deny` closes the request.
public enum DecisionVerdict: String, Codable, CaseIterable, Sendable {
  case approve
  case deny
}

/// `bound`: one Codex thread, proven per mutating request by the relay's attestation; v1
/// submissions are refused (OD-2). `compatibility`: no thread; the strict v1 wire contract is
/// served, routed only to the existing selection.
public enum EngagementMode: String, Codable, CaseIterable, Sendable {
  case bound
  case compatibility
}

/// The execution mode a task's capsule records, and the engagement's mode.
public enum ExecutionMode: String, Codable, CaseIterable, Sendable {
  /// The launcher's print mode, `claude -p` reading the brief from standard input; R2's only mode.
  case headless
  /// One interactive Claude Code process for the selected session, in a terminal the launcher
  /// owns (plan R3 D11). You switch the engagement to it and back (plan R3 D9).
  case interactive
}

/// The operations an R1a authority implements.
public enum DecisionOperation: String, Codable, CaseIterable, Sendable {
  case engagementCreate = "engagement_create"
  case engagementClose = "engagement_close"
  case credentialRotate = "credential_rotate"
  case createAndSelect = "create_and_select"
  case `switch`
  case selectExisting = "select_existing"
  case create
  case cancelDeferred = "cancel_deferred"
  case recoverResolve = "recover_resolve"
  case extendDeadline = "extend_deadline"
}

/// The sixteen commands of the monitor protocol (plan R3 9.2).
public enum CommandName: String, Codable, CaseIterable, Sendable {
  case codexTurnStart = "codex.turn.start"
  case codexTurnInterrupt = "codex.turn.interrupt"
  case codexRequestRespond = "codex.request.respond"
  case terminalInput = "terminal.input"
  case terminalResize = "terminal.resize"
  case terminalTakeControl = "terminal.take_control"
  case terminalHandBack = "terminal.hand_back"
  case terminalRelease = "terminal.release"
  case terminalDeliver = "terminal.deliver"
  case terminalRestart = "terminal.restart"
  case terminalAbortActivation = "terminal.abort_activation"
  case claudeStop = "claude.stop"
  case sessionDecisionDocument = "session.decision_document"
  case sessionDecide = "session.decide"
  case engagementSetMode = "engagement.set_mode"
  case gitRefresh = "git.refresh"
}

/// What a Stop targets (plan R3 6.7).
public enum StopTargetKind: String, Codable, CaseIterable, Sendable {
  /// The task whose turn is running, named by the request's `task_id`.
  case task
  /// The operator's own turn, by its turn id.
  case turn
  /// A process incarnation and its worker-side tool group, when no turn runs on a selected,
  /// unfrozen process: an idle process, an off-selection or frozen one, a switch's process whose
  /// exit cannot be confirmed, or an activation left uncertain.
  case process
}

/// Which canonical decision document `session.decision_document` asks for.
public enum DocumentSource: String, Codable, CaseIterable, Sendable {
  /// A change the operator initiates, by its `operation`.
  case issue
  /// The answer to a pending session request (approve or deny).
  case answer
  /// An `extend_deadline` for the request's task.
  case `extension`
}

/// Launcher instance + pid + start time + boot id: no two processes share it.
public struct ProcessIncarnation: Codable, Hashable, Sendable {
  public let launcherInstance: String
  public let pid: Int
  public let startTicks: Int
  public let bootID: String

  /// Creates a value from its fields.
  public init(launcherInstance: String, pid: Int, startTicks: Int, bootID: String) {
    self.launcherInstance = launcherInstance
    self.pid = pid
    self.startTicks = startTicks
    self.bootID = bootID
  }

  enum CodingKeys: String, CodingKey {
    case launcherInstance = "launcher_instance"
    case pid
    case startTicks = "start_ticks"
    case bootID = "boot_id"
  }
}

/// What the operator saw, which a command touching the Claude terminal must still match.
public struct Fence: Codable, Hashable, Sendable {
  public let claudeSessionID: String
  public let terminalID: String
  public let process: ProcessIncarnation
  public let selectionRevision: Int
  public let writerGeneration: Int

  /// Creates a value from its fields.
  public init(
    claudeSessionID: String, terminalID: String, process: ProcessIncarnation,
    selectionRevision: Int, writerGeneration: Int
  ) {
    self.claudeSessionID = claudeSessionID
    self.terminalID = terminalID
    self.process = process
    self.selectionRevision = selectionRevision
    self.writerGeneration = writerGeneration
  }

  enum CodingKeys: String, CodingKey {
    case claudeSessionID = "claude_session_id"
    case terminalID = "terminal_id"
    case process
    case selectionRevision = "selection_revision"
    case writerGeneration = "writer_generation"
  }
}

/// A Stop's exact target (plan R3 6.7).
public struct StopTarget: Codable, Hashable, Sendable {
  public let kind: StopTargetKind
  @Nullable public var turnID: String?
  @Nullable public var process: ProcessIncarnation?
  @Nullable public var transitionID: String?
  @Nullable public var controlGeneration: Int?

  /// Creates a value from its fields.
  public init(
    kind: StopTargetKind, turnID: String?, process: ProcessIncarnation?, transitionID: String?,
    controlGeneration: Int?
  ) {
    self.kind = kind
    self.turnID = turnID
    self.process = process
    self.transitionID = transitionID
    self.controlGeneration = controlGeneration
  }

  enum CodingKeys: String, CodingKey {
    case kind
    case turnID = "turn_id"
    case process
    case transitionID = "transition_id"
    case controlGeneration = "control_generation"
  }
}

/// `codex.turn.start`: a turn on the engagement's Codex thread, typed in the composer.
public struct CodexTurnStartArgs: Codable, Hashable, Sendable {
  public let threadID: String
  public let text: String

  /// Creates a value from its fields.
  public init(threadID: String, text: String) {
    self.threadID = threadID
    self.text = text
  }

  enum CodingKeys: String, CodingKey {
    case threadID = "thread_id"
    case text
  }
}

/// `codex.turn.interrupt`: interrupt the Codex turn shown running.
public struct CodexTurnInterruptArgs: Codable, Hashable, Sendable {
  public let threadID: String
  public let turnID: String

  /// Creates a value from its fields.
  public init(threadID: String, turnID: String) {
    self.threadID = threadID
    self.turnID = turnID
  }

  enum CodingKeys: String, CodingKey {
    case threadID = "thread_id"
    case turnID = "turn_id"
  }
}

/// `codex.request.respond`: the answer to one occurrence of a Codex server request.
public struct CodexRequestRespondArgs: Codable, Hashable, Sendable {
  @Nullable public var threadID: String?
  @Nullable public var turnID: String?
  @Nullable public var itemID: String?
  public let serverRequestID: JSONRPCID
  public let occurrenceID: String
  public let paramsSHA256: String
  public let pendingVersion: Int
  public let answer: [String: JSONValue]

  /// Creates a value from its fields.
  public init(
    threadID: String?, turnID: String?, itemID: String?, serverRequestID: JSONRPCID,
    occurrenceID: String, paramsSHA256: String, pendingVersion: Int, answer: [String: JSONValue]
  ) {
    self.threadID = threadID
    self.turnID = turnID
    self.itemID = itemID
    self.serverRequestID = serverRequestID
    self.occurrenceID = occurrenceID
    self.paramsSHA256 = paramsSHA256
    self.pendingVersion = pendingVersion
    self.answer = answer
  }

  enum CodingKeys: String, CodingKey {
    case threadID = "thread_id"
    case turnID = "turn_id"
    case itemID = "item_id"
    case serverRequestID = "server_request_id"
    case occurrenceID = "occurrence_id"
    case paramsSHA256 = "params_sha256"
    case pendingVersion = "pending_version"
    case answer
  }
}

/// `terminal.input`: bytes for a terminal, through its input arbiter (plan R3 6.6).
public struct TerminalInputArgs: Codable, Hashable, Sendable {
  public let terminalID: String
  public let data: Data
  @Nullable public var pendingVersion: Int?

  /// Creates a value from its fields.
  public init(terminalID: String, data: Data, pendingVersion: Int?) {
    self.terminalID = terminalID
    self.data = data
    self.pendingVersion = pendingVersion
  }

  enum CodingKeys: String, CodingKey {
    case terminalID = "terminal_id"
    case data
    case pendingVersion = "pending_version"
  }
}

/// `terminal.resize`: the PTY's window size, for everyone watching it (plan R3 D18).
public struct TerminalResizeArgs: Codable, Hashable, Sendable {
  public let terminalID: String
  public let rows: Int
  public let cols: Int

  /// Creates a value from its fields.
  public init(terminalID: String, rows: Int, cols: Int) {
    self.terminalID = terminalID
    self.rows = rows
    self.cols = cols
  }

  enum CodingKeys: String, CodingKey {
    case terminalID = "terminal_id"
    case rows
    case cols
  }
}

/// `terminal.take_control`, `terminal.hand_back` and `terminal.release`: the terminal whose writer
/// changes (plan R3 6.6).
public struct TerminalArgs: Codable, Hashable, Sendable {
  public let terminalID: String

  /// Creates a value from its fields.
  public init(terminalID: String) {
    self.terminalID = terminalID
  }

  enum CodingKeys: String, CodingKey {
    case terminalID = "terminal_id"
  }
}

/// `terminal.deliver`: the operator's manual delivery of the exact approved input, once (plan R3
/// 6.4, D26). `transition_id` names the activation it belongs to, if any.
public struct TerminalDeliverArgs: Codable, Hashable, Sendable {
  public let terminalID: String
  @Nullable public var transitionID: String?

  /// Creates a value from its fields.
  public init(terminalID: String, transitionID: String?) {
    self.terminalID = terminalID
    self.transitionID = transitionID
  }

  enum CodingKeys: String, CodingKey {
    case terminalID = "terminal_id"
    case transitionID = "transition_id"
  }
}

/// `terminal.restart`: start the selected session's Claude process again (plan R3 D11).
public struct TerminalRestartArgs: Codable, Hashable, Sendable {
  @Nullable public var terminalID: String?
  public let claudeSessionID: String
  public let selectionRevision: Int
  @Nullable public var writerGeneration: Int?

  /// Creates a value from its fields.
  public init(
    terminalID: String?, claudeSessionID: String, selectionRevision: Int, writerGeneration: Int?
  ) {
    self.terminalID = terminalID
    self.claudeSessionID = claudeSessionID
    self.selectionRevision = selectionRevision
    self.writerGeneration = writerGeneration
  }

  enum CodingKeys: String, CodingKey {
    case terminalID = "terminal_id"
    case claudeSessionID = "claude_session_id"
    case selectionRevision = "selection_revision"
    case writerGeneration = "writer_generation"
  }
}

/// `terminal.abort_activation`: close a switch's activation (plan R3 6.5, D25).
public struct AbortActivationArgs: Codable, Hashable, Sendable {
  public let transitionID: String
  @Nullable public var process: ProcessIncarnation?
  @Nullable public var controlGeneration: Int?

  /// Creates a value from its fields.
  public init(transitionID: String, process: ProcessIncarnation?, controlGeneration: Int?) {
    self.transitionID = transitionID
    self.process = process
    self.controlGeneration = controlGeneration
  }

  enum CodingKeys: String, CodingKey {
    case transitionID = "transition_id"
    case process
    case controlGeneration = "control_generation"
  }
}

/// `claude.stop`: Stop Claude, at its exact target (plan R3 6.7).
public struct ClaudeStopArgs: Codable, Hashable, Sendable {
  public let target: StopTarget

  /// Creates a value from its fields.
  public init(target: StopTarget) {
    self.target = target
  }
}

/// `session.decision_document`: ask the host for a canonical decision document to render and sign
/// (plan R3 D17).
public struct DecisionDocumentArgs: Codable, Hashable, Sendable {
  public let source: DocumentSource
  public let decisionID: String
  public let decidedBy: String
  @Nullable public var operation: DecisionOperation?
  @Nullable public var sessionRequestID: String?
  @Nullable public var verdict: DecisionVerdict?
  @Nullable public var approvalExpiresAt: Date?
  @Nullable public var cutoffAt: Date?
  @Nullable public var cutoffInSeconds: Int?
  @Nullable public var instructions: DecisionInstructions?
  @Nullable public var newDeadlineAt: Date?
  @Nullable public var engagementID: String?
  @Nullable public var engagementMode: EngagementMode?
  @Nullable public var codexThreadID: String?
  @Nullable public var label: String?
  @Nullable public var workdir: String?
  @Nullable public var sessionID: String?
  @Nullable public var purpose: String?
  @Nullable public var brief: String?
  @Nullable public var holdID: String?
  @Nullable public var resolution: String?

  /// Creates a value from its fields.
  public init(
    source: DocumentSource, decisionID: String, decidedBy: String, operation: DecisionOperation?,
    sessionRequestID: String?, verdict: DecisionVerdict?, approvalExpiresAt: Date?, cutoffAt: Date?,
    cutoffInSeconds: Int?, instructions: DecisionInstructions?, newDeadlineAt: Date?,
    engagementID: String?, engagementMode: EngagementMode?, codexThreadID: String?, label: String?,
    workdir: String?, sessionID: String?, purpose: String?, brief: String?, holdID: String?,
    resolution: String?
  ) {
    self.source = source
    self.decisionID = decisionID
    self.decidedBy = decidedBy
    self.operation = operation
    self.sessionRequestID = sessionRequestID
    self.verdict = verdict
    self.approvalExpiresAt = approvalExpiresAt
    self.cutoffAt = cutoffAt
    self.cutoffInSeconds = cutoffInSeconds
    self.instructions = instructions
    self.newDeadlineAt = newDeadlineAt
    self.engagementID = engagementID
    self.engagementMode = engagementMode
    self.codexThreadID = codexThreadID
    self.label = label
    self.workdir = workdir
    self.sessionID = sessionID
    self.purpose = purpose
    self.brief = brief
    self.holdID = holdID
    self.resolution = resolution
  }

  enum CodingKeys: String, CodingKey {
    case source
    case decisionID = "decision_id"
    case decidedBy = "decided_by"
    case operation
    case sessionRequestID = "session_request_id"
    case verdict
    case approvalExpiresAt = "approval_expires_at"
    case cutoffAt = "cutoff_at"
    case cutoffInSeconds = "cutoff_in_seconds"
    case instructions
    case newDeadlineAt = "new_deadline_at"
    case engagementID = "engagement_id"
    case engagementMode = "engagement_mode"
    case codexThreadID = "codex_thread_id"
    case label
    case workdir
    case sessionID = "session_id"
    case purpose
    case brief
    case holdID = "hold_id"
    case resolution
  }
}

/// `session.decide`: a decision document's exact bytes and the operator's SSH signature over them,
/// which the host verifies and applies (plan R3 D17).
public struct DecideArgs: Codable, Hashable, Sendable {
  public let document: Data
  public let signature: String

  /// Creates a value from its fields.
  public init(document: Data, signature: String) {
    self.document = document
    self.signature = signature
  }
}

/// `engagement.set_mode`: switch the engagement's execution mode (plan R3 D9).
///
/// Switching is a fenced action of yours (plan R3 6.2), but before a process exists its five fence
/// values do not, so the arguments carry what you saw, as `terminal.restart` does: the selected
/// session and the selection's revision (both `nil` when no session was shown), and the live
/// terminal with its writer generation (both `nil` when none was shown). The two pairs are
/// independent: a terminal can outlive the engagement whose session it was started for, so it is
/// named whether or not a session is selected. The host refuses a pair set by half as an invalid
/// request, and any difference from its own state as `denied: stale_fence`.
public struct SetModeArgs: Codable, Hashable, Sendable {
  public let engagementID: String
  public let mode: ExecutionMode
  @Nullable public var claudeSessionID: String?
  @Nullable public var selectionRevision: Int?
  @Nullable public var terminalID: String?
  @Nullable public var writerGeneration: Int?

  /// Creates a value from its fields.
  public init(
    engagementID: String, mode: ExecutionMode, claudeSessionID: String?, selectionRevision: Int?,
    terminalID: String?, writerGeneration: Int?
  ) {
    self.engagementID = engagementID
    self.mode = mode
    self.claudeSessionID = claudeSessionID
    self.selectionRevision = selectionRevision
    self.terminalID = terminalID
    self.writerGeneration = writerGeneration
  }

  enum CodingKeys: String, CodingKey {
    case engagementID = "engagement_id"
    case mode
    case claudeSessionID = "claude_session_id"
    case selectionRevision = "selection_revision"
    case terminalID = "terminal_id"
    case writerGeneration = "writer_generation"
  }
}

/// `git.refresh`: read an agent's Git state now, rather than at the next 2 s refresh.
public struct GitRefreshArgs: Codable, Hashable, Sendable {
  public let agent: Agent

  /// Creates a value from its fields.
  public init(agent: Agent) {
    self.agent = agent
  }
}

/// A command's arguments, one form per command: the request's `command` names which.
public enum CommandArgs: Encodable, Hashable, Sendable {
  /// The arguments of `codexTurnStart`.
  case codexTurnStart(CodexTurnStartArgs)
  /// The arguments of `codexTurnInterrupt`.
  case codexTurnInterrupt(CodexTurnInterruptArgs)
  /// The arguments of `codexRequestRespond`.
  case codexRequestRespond(CodexRequestRespondArgs)
  /// The arguments of `terminalInput`.
  case terminalInput(TerminalInputArgs)
  /// The arguments of `terminalResize`.
  case terminalResize(TerminalResizeArgs)
  /// The arguments of `terminalTakeControl`, `terminalHandBack`, `terminalRelease`.
  case terminal(TerminalArgs)
  /// The arguments of `terminalDeliver`.
  case terminalDeliver(TerminalDeliverArgs)
  /// The arguments of `terminalRestart`.
  case terminalRestart(TerminalRestartArgs)
  /// The arguments of `terminalAbortActivation`.
  case abortActivation(AbortActivationArgs)
  /// The arguments of `claudeStop`.
  case claudeStop(ClaudeStopArgs)
  /// The arguments of `sessionDecisionDocument`.
  case decisionDocument(DecisionDocumentArgs)
  /// The arguments of `sessionDecide`.
  case decide(DecideArgs)
  /// The arguments of `engagementSetMode`.
  case setMode(SetModeArgs)
  /// The arguments of `gitRefresh`.
  case gitRefresh(GitRefreshArgs)

  /// Reads the arguments in the form `command` takes.
  public init(command: CommandName, from decoder: any Decoder) throws {
    switch command {
    case .codexTurnStart:
      self = .codexTurnStart(try CodexTurnStartArgs(from: decoder))
    case .codexTurnInterrupt:
      self = .codexTurnInterrupt(try CodexTurnInterruptArgs(from: decoder))
    case .codexRequestRespond:
      self = .codexRequestRespond(try CodexRequestRespondArgs(from: decoder))
    case .terminalInput:
      self = .terminalInput(try TerminalInputArgs(from: decoder))
    case .terminalResize:
      self = .terminalResize(try TerminalResizeArgs(from: decoder))
    case .terminalTakeControl, .terminalHandBack, .terminalRelease:
      self = .terminal(try TerminalArgs(from: decoder))
    case .terminalDeliver:
      self = .terminalDeliver(try TerminalDeliverArgs(from: decoder))
    case .terminalRestart:
      self = .terminalRestart(try TerminalRestartArgs(from: decoder))
    case .terminalAbortActivation:
      self = .abortActivation(try AbortActivationArgs(from: decoder))
    case .claudeStop:
      self = .claudeStop(try ClaudeStopArgs(from: decoder))
    case .sessionDecisionDocument:
      self = .decisionDocument(try DecisionDocumentArgs(from: decoder))
    case .sessionDecide:
      self = .decide(try DecideArgs(from: decoder))
    case .engagementSetMode:
      self = .setMode(try SetModeArgs(from: decoder))
    case .gitRefresh:
      self = .gitRefresh(try GitRefreshArgs(from: decoder))
    }
  }

  /// Writes the arguments' own keys.
  public func encode(to encoder: any Encoder) throws {
    switch self {
    case .codexTurnStart(let value):
      try value.encode(to: encoder)
    case .codexTurnInterrupt(let value):
      try value.encode(to: encoder)
    case .codexRequestRespond(let value):
      try value.encode(to: encoder)
    case .terminalInput(let value):
      try value.encode(to: encoder)
    case .terminalResize(let value):
      try value.encode(to: encoder)
    case .terminal(let value):
      try value.encode(to: encoder)
    case .terminalDeliver(let value):
      try value.encode(to: encoder)
    case .terminalRestart(let value):
      try value.encode(to: encoder)
    case .abortActivation(let value):
      try value.encode(to: encoder)
    case .claudeStop(let value):
      try value.encode(to: encoder)
    case .decisionDocument(let value):
      try value.encode(to: encoder)
    case .decide(let value):
      try value.encode(to: encoder)
    case .setMode(let value):
      try value.encode(to: encoder)
    case .gitRefresh(let value):
      try value.encode(to: encoder)
    }
  }
}

/// The body of `POST /m1/commands`.
public struct CommandRequest: Codable, Hashable, Sendable {
  /// The protocol version, `v`: always `ProtocolVersion.current`.
  public let version: ProtocolVersion
  /// The request's id, a canonical lowercase UUID the app chooses and keeps for a retry.
  public let requestID: String
  /// The command.
  public let command: CommandName
  /// The fence, or `nil` for a command that takes none.
  public let fence: Fence?
  /// The task the command concerns, or `nil`.
  public let taskID: String?
  /// The arguments, in the form `command` takes.
  public let args: CommandArgs

  /// Creates a request of the current protocol version.
  public init(
    requestID: String, command: CommandName, fence: Fence?, taskID: String?, args: CommandArgs
  ) {
    self.version = .current
    self.requestID = requestID
    self.command = command
    self.fence = fence
    self.taskID = taskID
    self.args = args
  }

  enum CodingKeys: String, CodingKey {
    case version = "v"
    case requestID = "request_id"
    case command
    case fence
    case taskID = "task_id"
    case args
  }

  /// Reads a request: every key required, `fence` and `task_id` possibly null.
  public init(from decoder: any Decoder) throws {
    let container = try decoder.container(keyedBy: CodingKeys.self)
    version = try container.decode(ProtocolVersion.self, forKey: .version)
    requestID = try container.decode(String.self, forKey: .requestID)
    command = try container.decode(CommandName.self, forKey: .command)
    fence = try container.decode(Nullable<Fence>.self, forKey: .fence).wrappedValue
    taskID = try container.decode(Nullable<String>.self, forKey: .taskID).wrappedValue
    args = try CommandArgs(command: command, from: container.superDecoder(forKey: .args))
  }

  /// Writes the request, `null` for an absent fence or task.
  public func encode(to encoder: any Encoder) throws {
    var container = encoder.container(keyedBy: CodingKeys.self)
    try container.encode(version, forKey: .version)
    try container.encode(requestID, forKey: .requestID)
    try container.encode(command, forKey: .command)
    try container.encode(Nullable(wrappedValue: fence), forKey: .fence)
    try container.encode(Nullable(wrappedValue: taskID), forKey: .taskID)
    try container.encode(args, forKey: .args)
  }
}

/// A decision's instructions: one text, or a list of lines.
public enum DecisionInstructions: Codable, Hashable, Sendable {
  /// One text.
  case text(String)
  /// A list of lines.
  case lines([String])

  /// Reads a string or an array of strings; any other value fails.
  public init(from decoder: any Decoder) throws {
    let container = try decoder.singleValueContainer()
    if let value = try? container.decode(String.self) {
      self = .text(value)
    } else {
      self = .lines(try container.decode([String].self))
    }
  }

  /// Writes the instructions in the form they were read.
  public func encode(to encoder: any Encoder) throws {
    var container = encoder.singleValueContainer()
    switch self {
    case .text(let value):
      try container.encode(value)
    case .lines(let value):
      try container.encode(value)
    }
  }
}
