import Foundation

/// What one health entry measures. A healthy link never implies a signed-in provider, so the links
/// and the providers are separate entries. A value a later host adds is read as
/// `OpenValue.unknown`.
public enum HealthComponent: String, Codable, CaseIterable, Sendable {
  /// The app's connection to the host; the app measures it itself, and the host never sends it.
  case appHost = "app_host"
  /// `host_launcher`, `host_executor`, `host_relay`: the host's component links.
  case hostLauncher = "host_launcher"
  case hostExecutor = "host_executor"
  case hostRelay = "host_relay"
  /// The route from Codex to the agent gateway, as the relay checks it.
  case codexGatewayRoute = "codex_gateway_route"
  /// Claude's observed availability (hooks, status line, metrics, authentication or API errors).
  case claudeAvailability = "claude_availability"
  /// Codex's (`account/read`, turn errors, rate-limit reads).
  case codexAvailability = "codex_availability"
}

/// An entry's state: `ok`; `failing` (the latest measurement failed); `stale` (past its freshness
/// deadline); `unknown` (never measured). A value a later host adds is read as `OpenValue.unknown`.
public enum HealthState: String, Codable, CaseIterable, Sendable {
  case ok
  case failing
  case stale
  case unknown
}

/// A health entry: what was measured, the last success, the latest failure and its reason, the
/// freshness deadline and how to reconnect (plan R3 8.3).
public struct HealthItem: Codable, Hashable, Sendable {
  public let component: OpenValue<HealthComponent>
  public let state: OpenValue<HealthState>
  public let measured: String
  @Nullable public var lastSuccessAt: Date?
  @Nullable public var latestFailureAt: Date?
  @Nullable public var latestFailureReason: String?
  @Nullable public var freshUntil: Date?
  public let reconnect: String

  enum CodingKeys: String, CodingKey {
    case component
    case state
    case measured
    case lastSuccessAt = "last_success_at"
    case latestFailureAt = "latest_failure_at"
    case latestFailureReason = "latest_failure_reason"
    case freshUntil = "fresh_until"
    case reconnect
  }
}
