import Foundation

/// What an item shows. A value a later host adds is read as `OpenValue.unknown`.
public enum CodexItemKind: String, Codable, CaseIterable, Sendable {
  case message
  case reasoning
  case tool
  case fileChange = "file_change"
  case turn
  case pendingRequest = "pending_request"
  case resolution
  case alert
  case writer
}

/// Where the item's turn was entered: the app's composer or the TUI in the terminal; `unknown` when
/// that is not known or the item belongs to no turn. A value a later host adds is read as
/// `OpenValue.unknown`.
public enum Surface: String, Codable, CaseIterable, Sendable {
  case composer
  case terminal
  case unknown
}

/// A turn's status: running, `interrupt_sent` once Interrupt sent `turn/interrupt`, then the status
/// `turn/completed` reported. A value a later host adds is read as `OpenValue.unknown`.
public enum TurnStatus: String, Codable, CaseIterable, Sendable {
  case inProgress = "in_progress"
  case interruptSent = "interrupt_sent"
  case completed
  case interrupted
  case failed
}

/// The app-server connection a server request was seen on: the relay's own, or the TUI's upstream,
/// which the relay's proxy holds. A value a later host adds is read as `OpenValue.unknown`.
public enum RequestConnection: String, Codable, CaseIterable, Sendable {
  case relay
  case tui
}

/// A server request occurrence's state on the relay's board. A value a later host adds is read as
/// `OpenValue.unknown`.
public enum CodexRequestState: String, Codable, CaseIterable, Sendable {
  case pending
  case resolved
  case superseded
  case ended
}

/// How a resolved occurrence was answered, or why a superseded or ended one stopped being pending.
/// A value a later host adds is read as `OpenValue.unknown`.
public enum RequestResolution: String, Codable, CaseIterable, Sendable {
  case answered
  case answeredElsewhere = "answered_elsewhere"
  case answeredByUnknownClient = "answered_by_unknown_client"
  case declined
  case interrupted
  case successor
  case connectionEnded = "connection_ended"
  case turnCompleted = "turn_completed"
  case relayRestarted = "relay_restarted"
}

/// What the relay alerts about: an answer it did not send itself, or a TUI request that would have
/// moved the TUI off thread C, refused by its proxy. A value a later host adds is read as
/// `OpenValue.unknown`.
public enum CodexAlert: String, Codable, CaseIterable, Sendable {
  case answeredByUnknownClient = "answered_by_unknown_client"
  case threadChangeRefused = "thread_change_refused"
}

/// The one surface that writes to thread C, where the relay keeps one writer. A value a later host
/// adds is read as `OpenValue.unknown`.
public enum WriterSurface: String, Codable, CaseIterable, Sendable {
  case composer
  case terminal
}

/// A server request occurrence as the relay's board shows it, parameters included.
public struct ServerRequestView: Codable, Hashable, Sendable {
  public let occurrenceID: String
  public let connection: OpenValue<RequestConnection>
  public let connectionIncarnation: String
  public let sequence: Int
  public let serverRequestID: JSONRPCID
  public let method: String
  @Nullable public var codexThreadID: String?
  @Nullable public var turnID: String?
  @Nullable public var itemID: String?
  @Nullable public var approvalID: String?
  public let paramsSHA256: String
  public let params: [String: JSONValue]
  public let answerable: Bool
  public let recorded: Bool
  @Nullable public var answeredElsewhereBy: String?
  public let seenAt: Date
  public let twins: [String]

  enum CodingKeys: String, CodingKey {
    case occurrenceID = "occurrence_id"
    case connection
    case connectionIncarnation = "connection_incarnation"
    case sequence
    case serverRequestID = "server_request_id"
    case method
    case codexThreadID = "codex_thread_id"
    case turnID = "turn_id"
    case itemID = "item_id"
    case approvalID = "approval_id"
    case paramsSHA256 = "params_sha256"
    case params
    case answerable
    case recorded
    case answeredElsewhereBy = "answered_elsewhere_by"
    case seenAt = "seen_at"
    case twins
  }
}

/// One item of the `codex` channel and of the snapshot's `codex.pending` and `codex.recent`.
public struct CodexItem: Codable, Hashable, Sendable {
  public let seq: Int
  public let itemKind: OpenValue<CodexItemKind>
  public let threadID: String
  @Nullable public var parentThreadID: String?
  @Nullable public var turnID: String?
  @Nullable public var itemID: String?
  public let at: Date
  public let surface: OpenValue<Surface>
  @Nullable public var text: String?
  public let delta: Bool
  @Nullable public var turnStatus: OpenValue<TurnStatus>?
  @Nullable public var request: ServerRequestView?
  @Nullable public var requestState: OpenValue<CodexRequestState>?
  @Nullable public var resolution: OpenValue<RequestResolution>?
  @Nullable public var pendingVersion: Int?
  @Nullable public var alert: OpenValue<CodexAlert>?
  @Nullable public var writerSurface: OpenValue<WriterSurface>?

  enum CodingKeys: String, CodingKey {
    case seq
    case itemKind = "item_kind"
    case threadID = "thread_id"
    case parentThreadID = "parent_thread_id"
    case turnID = "turn_id"
    case itemID = "item_id"
    case at
    case surface
    case text
    case delta
    case turnStatus = "turn_status"
    case request
    case requestState = "request_state"
    case resolution
    case pendingVersion = "pending_version"
    case alert
    case writerSurface = "writer_surface"
  }
}

/// A JSON-RPC request id as Codex's app server sends it: an integer or a string.
public enum JSONRPCID: Codable, Hashable, Sendable {
  /// An integer id.
  case integer(Int)
  /// A string id.
  case string(String)

  /// Reads an integer or a string; any other value fails.
  public init(from decoder: any Decoder) throws {
    let container = try decoder.singleValueContainer()
    if let value = try? container.decode(Int.self) {
      self = .integer(value)
    } else {
      self = .string(try container.decode(String.self))
    }
  }

  /// Writes the id as it was read.
  public func encode(to encoder: any Encoder) throws {
    var container = encoder.singleValueContainer()
    switch self {
    case .integer(let value):
      try container.encode(value)
    case .string(let value):
      try container.encode(value)
    }
  }
}
