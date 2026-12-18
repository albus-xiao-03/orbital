import Foundation

/// Times for display: in your time zone, with UTC beside it (plan R3 5.3), and how far a time is
/// from now (plan R3 6.5).
///
/// Times travel as UTC, and only their display uses a zone. The zone and the clock are injected,
/// so the same inputs give the same text on every machine. A time is shown to the whole second,
/// cut toward the past, and a duration to its two largest units, cut toward zero.
public struct TimeFormatting: Sendable {
  /// The text shown for a time outside the years 1 to 9999, which the host never sends.
  public static let unrepresentable = "—"

  /// The zone times are shown in, beside UTC.
  public let zone: TimeZone

  private let clock: @Sendable () -> Date

  /// Times shown in `zone`, with `clock` telling now.
  public init(
    zone: TimeZone = .autoupdatingCurrent,
    clock: @escaping @Sendable () -> Date = { Date() }
  ) {
    self.zone = zone
    self.clock = clock
  }

  /// `date` in the zone, with the zone's offset from UTC then: `2026-12-17 10:15:30 +01:00`.
  public func local(_ date: Date) -> String {
    guard let seconds = Self.wholeSeconds(date) else { return Self.unrepresentable }
    let offset = zone.secondsFromGMT(for: date)
    guard let wall = Self.wallClock(seconds + offset) else { return Self.unrepresentable }
    return "\(wall) \(Self.offsetText(offset))"
  }

  /// `date` in UTC: `2026-12-17 09:15:30 UTC`.
  public func utc(_ date: Date) -> String {
    guard let seconds = Self.wholeSeconds(date), let wall = Self.wallClock(seconds) else {
      return Self.unrepresentable
    }
    return "\(wall) UTC"
  }

  /// `date` in the zone with UTC beside it: `2026-12-17 10:15:30 +01:00 (09:15:30 UTC)`.
  ///
  /// UTC's date is shown as well when it is not the zone's, as in
  /// `2026-12-18 01:15:30 +10:00 (2026-12-17 15:15:30 UTC)`, and a zone at UTC's offset shows
  /// UTC alone.
  public func instant(_ date: Date) -> String {
    guard let seconds = Self.wholeSeconds(date), let utcWall = Self.wallClock(seconds) else {
      return Self.unrepresentable
    }
    let offset = zone.secondsFromGMT(for: date)
    guard offset != 0 else { return "\(utcWall) UTC" }
    guard let wall = Self.wallClock(seconds + offset) else { return Self.unrepresentable }
    // Both read `YYYY-MM-DD HH:MM:SS`: the date, a space and the time of day.
    let sameDate = wall.prefix(10) == utcWall.prefix(10)
    let utcText = sameDate ? String(utcWall.dropFirst(11)) : utcWall
    return "\(wall) \(Self.offsetText(offset)) (\(utcText) UTC)"
  }

  /// How far `date` is from now: `in 1 h 05 min`, `12 s ago`, or `now` within a second of it.
  public func relative(_ date: Date) -> String {
    guard let then = Self.microseconds(date), let now = Self.microseconds(clock()) else {
      return Self.unrepresentable
    }
    let seconds = (then - now) / 1_000_000
    if seconds > 0 {
      return "in " + Self.duration(seconds: seconds)
    }
    if seconds < 0 {
      return Self.duration(seconds: -seconds) + " ago"
    }
    return "now"
  }

  /// A duration in its two largest units, cut toward zero: `45 s`, `4 min 05 s`, `1 h 05 min`,
  /// `2 d 03 h`. A negative duration has a leading `-`.
  public static func duration(seconds: Int) -> String {
    let sign = seconds < 0 ? "-" : ""
    let total = seconds.magnitude
    let (days, hours) = (total / 86_400, total / 3_600 % 24)
    let (minutes, rest) = (total / 60 % 60, total % 60)
    if days > 0 {
      return "\(sign)\(days) d \(twoDigits(hours)) h"
    }
    if hours > 0 {
      return "\(sign)\(hours) h \(twoDigits(minutes)) min"
    }
    if minutes > 0 {
      return "\(sign)\(minutes) min \(twoDigits(rest)) s"
    }
    return "\(sign)\(rest) s"
  }

  /// `date` in whole microseconds since 1970, or `nil` outside the host's years 1 to 9999.
  private static func microseconds(_ date: Date) -> Int? {
    guard JSONCoding.formatTime(date) != nil else { return nil }
    return Int((date.timeIntervalSince1970 * 1_000_000).rounded())
  }

  /// `date` in whole seconds since 1970, cut toward the past, or `nil` outside the years 1 to 9999.
  private static func wholeSeconds(_ date: Date) -> Int? {
    guard let micros = microseconds(date) else { return nil }
    let (quotient, remainder) = micros.quotientAndRemainder(dividingBy: 1_000_000)
    return remainder < 0 ? quotient - 1 : quotient
  }

  /// The UTC wall clock `seconds` after 1970 as `YYYY-MM-DD HH:MM:SS`, or `nil` outside the
  /// years 1 to 9999.
  private static func wallClock(_ seconds: Int) -> String? {
    // The host's form of a whole second is `YYYY-MM-DDTHH:MM:SSZ`.
    let date = Date(timeIntervalSince1970: TimeInterval(seconds))
    guard let text = JSONCoding.formatTime(date) else { return nil }
    return "\(text.prefix(10)) \(text.dropFirst(11).dropLast())"
  }

  /// An offset from UTC as `+HH:MM`, or `+HH:MM:SS` when it is not in whole minutes.
  private static func offsetText(_ offset: Int) -> String {
    let sign = offset < 0 ? "-" : "+"
    let total = offset.magnitude
    var text = "\(sign)\(twoDigits(total / 3_600)):\(twoDigits(total / 60 % 60))"
    if total % 60 != 0 {
      text += ":\(twoDigits(total % 60))"
    }
    return text
  }

  /// `value` in decimal, with a leading zero below 10.
  private static func twoDigits(_ value: UInt) -> String {
    value < 10 ? "0\(value)" : "\(value)"
  }
}
