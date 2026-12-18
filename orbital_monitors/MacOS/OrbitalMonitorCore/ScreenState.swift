import Foundation

/// A terminal's screen as one escape sequence, and where in its output it stands.
public struct ScreenState: Codable, Hashable, Sendable {
  public let terminalID: String
  public let offset: Int
  public let data: Data
  public let rows: Int
  public let cols: Int
  public let takenAt: Date

  enum CodingKeys: String, CodingKey {
    case terminalID = "terminal_id"
    case offset
    case data
    case rows
    case cols
    case takenAt = "taken_at"
  }
}
