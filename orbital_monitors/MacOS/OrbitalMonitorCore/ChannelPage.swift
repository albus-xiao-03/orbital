import Foundation

/// How an event is carried and bounded. A value a later host adds is read as `OpenValue.unknown`.
public enum EventClass: String, Codable, CaseIterable, Sendable {
  /// Carried on the executor's state stream and always given room: each kind draws on its part of
  /// the task's control reserve (`ReservePart`).
  case control
  /// Milestones, on the progress stream; rate-limited, refused first when the outbox fills, and the
  /// first space reclaimed.
  case progress
}

/// What an event reports. Its origin, class and reserve part follow from the kind. A value a later
/// host adds is read as `OpenValue.unknown`.
public enum EventKind: String, Codable, CaseIterable, Sendable {
  case taskAccepted = "task_accepted"
  case taskDeferred = "task_deferred"
  case sessionVerified = "session_verified"
  case skillLoaded = "skill_loaded"
  case skillEvidence = "skill_evidence"
  case milestone
  case blocker
  case question
  case reply
  case replyForwarded = "reply_forwarded"
  case replyServed = "reply_served"
  case replyAcknowledged = "reply_acknowledged"
  case replyNotDelivered = "reply_not_delivered"
  case replyRedeliveryRefused = "reply_redelivery_refused"
  case replyUsed = "reply_used"
  case handoff
  case taskSettled = "task_settled"
  case deadlineReached = "deadline_reached"
  case termination
  case terminalBound = "terminal_bound"
  case promptDelivered = "prompt_delivered"
  case promptAccepted = "prompt_accepted"
}

/// The component that chose an event's id and published it. A value a later host adds is read as
/// `OpenValue.unknown`.
public enum EventOrigin: String, Codable, CaseIterable, Sendable {
  /// The reporting helper, under the task's capability, through the worker socket.
  case worker
  /// The Codex-side client (a `reply`).
  case codex
  /// The host service (lifecycle events and receipts it records itself).
  case host
  /// The executor (reply receipts), relayed over its state stream.
  case executor
}

/// One of R2's task events as the `events` channel serves it, its payload as JSON.
public struct TaskEventItem: Codable, Hashable, Sendable {
  public let protocolVersion: Int
  public let taskID: String
  public let eventID: String
  public let origin: OpenValue<EventOrigin>
  public let kind: OpenValue<EventKind>
  public let eventClass: OpenValue<EventClass>
  public let seq: Int
  public let at: Date
  @Nullable public var receivedAt: Date?
  @Nullable public var executorSeq: Int?
  @Nullable public var claudeSessionID: String?
  @Nullable public var selectionRevision: Int?
  public let late: Bool
  public let payload: [String: JSONValue]
  public let compacted: Bool

  enum CodingKeys: String, CodingKey {
    case protocolVersion = "protocol_version"
    case taskID = "task_id"
    case eventID = "event_id"
    case origin
    case kind
    case eventClass = "class"
    case seq
    case at
    case receivedAt = "received_at"
    case executorSeq = "executor_seq"
    case claudeSessionID = "claude_session_id"
    case selectionRevision = "selection_revision"
    case late
    case payload
    case compacted
  }
}

/// The three channels: whole-state updates, R2's task events, and the Codex view.
public enum Channel: String, Codable, CaseIterable, Sendable {
  case status
  case events
  case codex
}

/// What a `status` item carries; each kind updates its part of the snapshot. A value a later host
/// adds is read as `OpenValue.unknown`.
public enum StatusKind: String, Codable, CaseIterable, Sendable {
  case selection
  case binding
  case terminal
  case health
  case metrics
  case usage
  case versions
  case command
}

/// A status item's value: the whole current object of its kind.
public enum StatusValue: Encodable, Hashable, Sendable {
  /// A `selection` item's object.
  case selection(SelectionView)
  /// A `binding` item's object.
  case binding(TaskBindingView)
  /// A `terminal` item's object.
  case terminal(TerminalState)
  /// A `health` item's object.
  case health(HealthItem)
  /// A `metrics` item's object.
  case metrics(MetricsSample)
  /// A `usage` item's object.
  case usage(UsageView)
  /// A `versions` item's object.
  case versions(Versions)
  /// A `command` item's object.
  case command(CommandOutcome)
  /// The object of a kind this build does not know, as JSON.
  case unknown(JSONValue)

  /// Reads the object of `kind`.
  public init(kind: OpenValue<StatusKind>, from decoder: any Decoder) throws {
    switch kind {
    case .known(.selection):
      self = .selection(try SelectionView(from: decoder))
    case .known(.binding):
      self = .binding(try TaskBindingView(from: decoder))
    case .known(.terminal):
      self = .terminal(try TerminalState(from: decoder))
    case .known(.health):
      self = .health(try HealthItem(from: decoder))
    case .known(.metrics):
      self = .metrics(try MetricsSample(from: decoder))
    case .known(.usage):
      self = .usage(try UsageView(from: decoder))
    case .known(.versions):
      self = .versions(try Versions(from: decoder))
    case .known(.command):
      self = .command(try CommandOutcome(from: decoder))
    case .unknown:
      self = .unknown(try JSONValue(from: decoder))
    }
  }

  /// Writes the object.
  public func encode(to encoder: any Encoder) throws {
    switch self {
    case .selection(let value):
      try value.encode(to: encoder)
    case .binding(let value):
      try value.encode(to: encoder)
    case .terminal(let value):
      try value.encode(to: encoder)
    case .health(let value):
      try value.encode(to: encoder)
    case .metrics(let value):
      try value.encode(to: encoder)
    case .usage(let value):
      try value.encode(to: encoder)
    case .versions(let value):
      try value.encode(to: encoder)
    case .command(let value):
      try value.encode(to: encoder)
    case .unknown(let value):
      try value.encode(to: encoder)
    }
  }
}

/// A `status` item: the whole current object of its kind, never a delta, or `nil` once the object
/// is gone. `id` names the object, `nil` for a single object.
public struct StatusItem: Codable, Hashable, Sendable {
  /// What the object is.
  public let kind: OpenValue<StatusKind>
  /// The object's id, or `nil` for a single object.
  public let id: String?
  /// The object's whole current value, or `nil` when the object is gone.
  public let value: StatusValue?

  enum CodingKeys: String, CodingKey {
    case kind
    case id
    case value
  }

  /// Reads an item, its value as the object its kind names.
  public init(from decoder: any Decoder) throws {
    let container = try decoder.container(keyedBy: CodingKeys.self)
    kind = try container.decode(OpenValue<StatusKind>.self, forKey: .kind)
    id = try container.decode(Nullable<String>.self, forKey: .id).wrappedValue
    if try container.decodeNil(forKey: .value) {
      value = nil
    } else {
      value = try StatusValue(kind: kind, from: container.superDecoder(forKey: .value))
    }
  }

  /// Writes the item, `null` for an absent id or value.
  public func encode(to encoder: any Encoder) throws {
    var container = encoder.container(keyedBy: CodingKeys.self)
    try container.encode(kind, forKey: .kind)
    try container.encode(Nullable(wrappedValue: id), forKey: .id)
    try container.encode(Nullable(wrappedValue: value), forKey: .value)
  }
}

/// A page's items: every item is of the kind its channel serves.
public enum ChannelItems: Encodable, Hashable, Sendable {
  /// The `status` channel's items.
  case status([StatusItem])
  /// The `events` channel's items.
  case events([TaskEventItem])
  /// The `codex` channel's items.
  case codex([CodexItem])

  /// Reads the items `channel` serves.
  public init(channel: Channel, from decoder: any Decoder) throws {
    switch channel {
    case .status:
      self = .status(try [StatusItem](from: decoder))
    case .events:
      self = .events(try [TaskEventItem](from: decoder))
    case .codex:
      self = .codex(try [CodexItem](from: decoder))
    }
  }

  /// Writes the items.
  public func encode(to encoder: any Encoder) throws {
    switch self {
    case .status(let items):
      try items.encode(to: encoder)
    case .events(let items):
      try items.encode(to: encoder)
    case .codex(let items):
      try items.encode(to: encoder)
    }
  }
}

/// A page of one channel.
public struct ChannelPage: Codable, Hashable, Sendable {
  /// The channel the page is of.
  public let channel: Channel
  /// The request's cursor, or `nil` if it had none.
  public let cursor: String?
  /// The cursor to ask for the next page with.
  public let nextCursor: String
  /// Whether items were lost between the request's cursor and this page.
  public let gap: Bool
  /// The page's items.
  public let items: ChannelItems
  /// Whether more items are ready at once.
  public let more: Bool

  enum CodingKeys: String, CodingKey {
    case channel
    case cursor
    case nextCursor = "next_cursor"
    case gap
    case items
    case more
  }

  /// Reads a page, its items as its channel serves them.
  public init(from decoder: any Decoder) throws {
    let container = try decoder.container(keyedBy: CodingKeys.self)
    channel = try container.decode(Channel.self, forKey: .channel)
    cursor = try container.decode(Nullable<String>.self, forKey: .cursor).wrappedValue
    nextCursor = try container.decode(String.self, forKey: .nextCursor)
    gap = try container.decode(Bool.self, forKey: .gap)
    items = try ChannelItems(channel: channel, from: container.superDecoder(forKey: .items))
    more = try container.decode(Bool.self, forKey: .more)
  }

  /// Writes the page, `null` for an absent cursor.
  public func encode(to encoder: any Encoder) throws {
    var container = encoder.container(keyedBy: CodingKeys.self)
    try container.encode(channel, forKey: .channel)
    try container.encode(Nullable(wrappedValue: cursor), forKey: .cursor)
    try container.encode(nextCursor, forKey: .nextCursor)
    try container.encode(gap, forKey: .gap)
    try container.encode(items, forKey: .items)
    try container.encode(more, forKey: .more)
  }
}
