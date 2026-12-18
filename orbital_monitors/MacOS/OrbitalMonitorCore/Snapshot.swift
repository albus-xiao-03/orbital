import Foundation

/// Whether a part's value is there; one component down leaves the others updating. A value a later
/// host adds is read as `OpenValue.unknown`.
public enum PartState: String, Codable, CaseIterable, Sendable {
  case available
  case unavailable
}

/// A part's state: available, or unavailable with its reason (`not_offered` before the phase that
/// builds it, or a runtime outage such as `launcher_unreachable`).
public struct PartStatus: Codable, Hashable, Sendable {
  public let state: OpenValue<PartState>
  @Nullable public var reason: String?
}

/// Where to follow each channel from. The status parts are exactly what the host had published
/// at the status cursor, and the events cursor was taken before anything else, so following from
/// these cursors may repeat an item but never misses one. `codex` is `nil` while this host offers
/// no Codex channel.
public struct SnapshotCursors: Codable, Hashable, Sendable {
  public let status: String
  public let events: String
  @Nullable public var codex: String?
}

/// Thread C's current or last turn and its status.
public struct CodexTurn: Codable, Hashable, Sendable {
  public let turnID: String
  public let status: OpenValue<TurnStatus>

  enum CodingKeys: String, CodingKey {
    case turnID = "turn_id"
    case status
  }
}

/// Thread C's state: its subagent threads, listed under it; its turn; the pending requests with the
/// pending set's version, which keystrokes into the Codex pane carry; and its most recent items, in
/// order. The state is read after every item it lists, so no item is newer than the pending set and
/// no request still pending is resolved among them.
public struct CodexState: Codable, Hashable, Sendable {
  public let threadID: String
  public let subagentThreadIDs: [String]
  @Nullable public var turn: CodexTurn?
  public let pendingVersion: Int
  public let pending: [CodexItem]
  public let recent: [CodexItem]

  enum CodingKeys: String, CodingKey {
    case threadID = "thread_id"
    case subagentThreadIDs = "subagent_thread_ids"
    case turn
    case pendingVersion = "pending_version"
    case pending
    case recent
  }
}

/// Each agent's Git summary, `nil` while its worktree is not known to this host.
public struct GitSummaries: Codable, Hashable, Sendable {
  @Nullable public var claude: GitView?
  @Nullable public var codex: GitView?
}

/// The reply of `GET /m1/snapshot`.
public struct Snapshot: Codable, Hashable, Sendable {
  public let asOf: Date
  public let cursors: SnapshotCursors
  public let parts: [String: PartStatus]
  @Nullable public var selection: SelectionView?
  @Nullable public var terminals: [TerminalState]?
  @Nullable public var bindings: [TaskBindingView]?
  @Nullable public var codex: CodexState?
  @Nullable public var usage: [UsageView]?
  @Nullable public var git: GitSummaries?
  @Nullable public var metrics: MetricsSample?
  @Nullable public var health: [HealthItem]?
  @Nullable public var versions: Versions?
  @Nullable public var commands: [CommandOutcome]?

  enum CodingKeys: String, CodingKey {
    case asOf = "as_of"
    case cursors
    case parts
    case selection
    case terminals
    case bindings
    case codex
    case usage
    case git
    case metrics
    case health
    case versions
    case commands
  }
}
