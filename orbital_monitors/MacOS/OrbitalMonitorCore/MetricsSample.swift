import Foundation

/// The sampled host's identity: its name, the host instance and its macOS version (`nil` off
/// macOS).
public struct MetricsHost: Codable, Hashable, Sendable {
  public let name: String
  public let hostInstanceID: String
  @Nullable public var macosVersion: String?

  enum CodingKeys: String, CodingKey {
    case name
    case hostInstanceID = "host_instance_id"
    case macosVersion = "macos_version"
  }
}

/// The volume holding the sandboxes' storage: its use and its identity, with the path it holds.
public struct DiskVolume: Codable, Hashable, Sendable {
  public let usedBytes: Int
  public let freeBytes: Int
  public let mountPoint: String
  public let fileSystem: String
  public let device: String
  public let holds: String

  enum CodingKeys: String, CodingKey {
    case usedBytes = "used_bytes"
    case freeBytes = "free_bytes"
    case mountPoint = "mount_point"
    case fileSystem = "file_system"
    case device
    case holds
  }
}

/// A sandbox's own workspace volume, measured inside it (`statvfs` of its workdir) and labelled
/// with the sandbox.
public struct SandboxVolume: Codable, Hashable, Sendable {
  public let role: OpenValue<SandboxRole>
  @Nullable public var name: String?
  public let workdir: String
  public let usedBytes: Int
  public let freeBytes: Int
  public let sampledAt: Date

  enum CodingKeys: String, CodingKey {
    case role
    case name
    case workdir
    case usedBytes = "used_bytes"
    case freeBytes = "free_bytes"
    case sampledAt = "sampled_at"
  }
}

/// The snapshot's `metrics` and the `metrics` status item.
public struct MetricsSample: Codable, Hashable, Sendable {
  public let sampledAt: Date
  public let host: MetricsHost
  @Nullable public var cpuBusyPermille: Int?
  public let memoryUsedBytes: Int
  public let memoryTotalBytes: Int
  public let disk: DiskVolume
  public let sandboxes: [SandboxVolume]

  enum CodingKeys: String, CodingKey {
    case sampledAt = "sampled_at"
    case host
    case cpuBusyPermille = "cpu_busy_permille"
    case memoryUsedBytes = "memory_used_bytes"
    case memoryTotalBytes = "memory_total_bytes"
    case disk
    case sandboxes
  }
}
