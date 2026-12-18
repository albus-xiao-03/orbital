import Foundation

/// The two agents the monitor shows side by side: their terminals, Git views and usage.
public enum Agent: String, Codable, CaseIterable, Sendable {
  case claude
  case codex
}

/// What a configured sandbox does for the engagement. A value a later host adds is read as
/// `OpenValue.unknown`.
public enum SandboxRole: String, Codable, CaseIterable, Sendable {
  /// The launcher's sandbox, where the Claude process runs in its PTY.
  case launch
  /// The executor's sandbox, where the Claude process's tools run.
  case worker
  /// The relay's sandbox, where Codex's app server and terminal run.
  case codex
}

/// The versions the host knows; each is `nil` while unknown or unreachable.
public struct Versions: Codable, Hashable, Sendable {
  @Nullable public var orbital: String?
  @Nullable public var host: String?
  @Nullable public var launcher: String?
  @Nullable public var executor: String?
  @Nullable public var relay: String?
  @Nullable public var claudeCLI: String?
  @Nullable public var codexCLI: String?

  enum CodingKeys: String, CodingKey {
    case orbital
    case host
    case launcher
    case executor
    case relay
    case claudeCLI = "claude_cli"
    case codexCLI = "codex_cli"
  }
}

/// The machine the host service runs on: its name and operating system.
public struct HostIdentity: Codable, Hashable, Sendable {
  public let name: String
  public let os: String
  public let osVersion: String
  @Nullable public var macosVersion: String?

  enum CodingKeys: String, CodingKey {
    case name
    case os
    case osVersion = "os_version"
    case macosVersion = "macos_version"
  }
}

/// One configured sandbox, as the host reaches it through its link.
public struct SandboxEntry: Codable, Hashable, Sendable {
  public let role: OpenValue<SandboxRole>
  public let endpoint: String
  @Nullable public var name: String?
}

/// The body of `GET /m1/hello`, after the envelope.
public struct Hello: Codable, Hashable, Sendable {
  public let service: String
  public let protocols: [Int]
  public let capabilities: [String]
  public let startedAt: Date
  public let versions: Versions
  public let host: HostIdentity
  public let sandboxes: [SandboxEntry]

  enum CodingKeys: String, CodingKey {
    case service
    case protocols
    case capabilities
    case startedAt = "started_at"
    case versions
    case host
    case sandboxes
  }
}
