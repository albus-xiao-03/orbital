import Foundation

/// The three readings, never mixed: tokens consumed, the account's remaining allowance, and the
/// context window's occupancy (capacity, never shown as allowance). A value a later host adds is
/// read as `OpenValue.unknown`.
public enum ReadingKind: String, Codable, CaseIterable, Sendable {
  case sessionTokens = "session_tokens"
  case allowance
  case context
}

/// What a reading covers. A value a later host adds is read as `OpenValue.unknown`.
public enum UsageScope: String, Codable, CaseIterable, Sendable {
  case accountWindow = "account_window"
  case session
  case thread
  case turn
  case task
  case subagent
}

/// A reading's unit: tokens, or a percentage in basis points. A value a later host adds is read as
/// `OpenValue.unknown`.
public enum UsageUnit: String, Codable, CaseIterable, Sendable {
  case tokens
  case percentBp = "percent_bp"
}

/// Where a reading comes from (plan R3 8.1's source columns). A value a later host adds is read as
/// `OpenValue.unknown`.
public enum UsageSource: String, Codable, CaseIterable, Sendable {
  /// The provider's `usage` on each response, from the transcript.
  case transcriptUsage = "transcript_usage"
  /// `result.usage` in print mode (subagents excluded).
  case resultUsage = "result_usage"
  /// OpenTelemetry counters, a cross-check, always estimated.
  case otel
  /// The status line's `rate_limits` or `context_window`.
  case statusline
  /// Codex's `thread/tokenUsage/updated`.
  case threadTokenUsage = "thread_token_usage"
  /// Codex's `account/rateLimits/read` and `/updated`.
  case accountRateLimits = "account_rate_limits"
}

/// When a value was observed and until when it is fresh.
public struct Freshness: Codable, Hashable, Sendable {
  @Nullable public var observedAt: Date?
  @Nullable public var freshUntil: Date?
  public let stale: Bool
  @Nullable public var staleReason: String?
  @Nullable public var unavailableReason: String?

  enum CodingKeys: String, CodingKey {
    case observedAt = "observed_at"
    case freshUntil = "fresh_until"
    case stale
    case staleReason = "stale_reason"
    case unavailableReason = "unavailable_reason"
  }
}

/// Tokens consumed in a reading's scope; each count is `nil` when the source has none.
public struct TokenCounts: Codable, Hashable, Sendable {
  @Nullable public var total: Int?
  @Nullable public var latest: Int?
  @Nullable public var input: Int?
  @Nullable public var output: Int?
  @Nullable public var cacheRead: Int?
  @Nullable public var cacheCreation: Int?
  @Nullable public var reasoning: Int?

  enum CodingKeys: String, CodingKey {
    case total
    case latest
    case input
    case output
    case cacheRead = "cache_read"
    case cacheCreation = "cache_creation"
    case reasoning
  }
}

/// One account window's remaining allowance: the window (its provider label, such as `five_hour`,
/// and its length in minutes), the share used and remaining (`remaining_bp` is 10000 - `used_bp`),
/// and when it resets. A passed reset time never shows as replenished: the reading goes stale
/// instead.
public struct Allowance: Codable, Hashable, Sendable {
  @Nullable public var window: String?
  @Nullable public var windowMinutes: Int?
  @Nullable public var usedBp: Int?
  @Nullable public var remainingBp: Int?
  @Nullable public var resetsAt: Date?

  enum CodingKeys: String, CodingKey {
    case window
    case windowMinutes = "window_minutes"
    case usedBp = "used_bp"
    case remainingBp = "remaining_bp"
    case resetsAt = "resets_at"
  }
}

/// The context window's occupancy for a session and its model: the share used, the window's size
/// and the last turn's input tokens.
public struct ContextOccupancy: Codable, Hashable, Sendable {
  @Nullable public var usedBp: Int?
  @Nullable public var windowTokens: Int?
  @Nullable public var lastInputTokens: Int?

  enum CodingKeys: String, CodingKey {
    case usedBp = "used_bp"
    case windowTokens = "window_tokens"
    case lastInputTokens = "last_input_tokens"
  }
}

/// One reading, with exactly one of `tokens`, `allowance` or `context`, by its kind.
public struct UsageReading: Codable, Hashable, Sendable {
  public let reading: OpenValue<ReadingKind>
  public let scope: OpenValue<UsageScope>
  @Nullable public var scopeID: String?
  @Nullable public var parentScopeID: String?
  @Nullable public var addedToParent: Bool?
  public let unit: OpenValue<UsageUnit>
  public let source: OpenValue<UsageSource>
  public let estimated: Bool
  public let partial: Bool
  @Nullable public var segment: Int?
  public let freshness: Freshness
  @Nullable public var tokens: TokenCounts?
  @Nullable public var allowance: Allowance?
  @Nullable public var context: ContextOccupancy?

  enum CodingKeys: String, CodingKey {
    case reading
    case scope
    case scopeID = "scope_id"
    case parentScopeID = "parent_scope_id"
    case addedToParent = "added_to_parent"
    case unit
    case source
    case estimated
    case partial
    case segment
    case freshness
    case tokens
    case allowance
    case context
  }
}

/// The snapshot's `usage` entries and the `usage` status item: one provider's readings, each
/// complete with its source, scope, unit and freshness.
public struct UsageView: Codable, Hashable, Sendable {
  public let provider: Agent
  public let readings: [UsageReading]
}
