import Foundation

/// The bytes from `offset` to `next_offset`, and where the stream stands.
public struct TerminalChunk: Codable, Hashable, Sendable {
  public let terminalID: String
  public let data: Data
  public let offset: Int
  public let nextOffset: Int
  public let earliestOffset: Int
  public let gap: Bool
  public let ended: Bool
  public let status: OpenValue<TerminalStatus>
  @Nullable public var reason: String?
  @Nullable public var screen: ScreenState?

  enum CodingKeys: String, CodingKey {
    case terminalID = "terminal_id"
    case data
    case offset
    case nextOffset = "next_offset"
    case earliestOffset = "earliest_offset"
    case gap
    case ended
    case status
    case reason
    case screen
  }
}
