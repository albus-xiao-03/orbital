import Foundation

/// The JSON configuration shared by every message exchanged with the host service.
///
/// The host writes compact UTF-8 JSON with snake_case keys. Each message type spells its keys in
/// its own `CodingKeys`, so no key conversion is applied here. Times are UTC text in the host's
/// form (``formatTime(_:)``), exact bytes are standard base64 with padding, and a non-finite
/// number is refused in both directions.
public enum JSONCoding {
  /// An encoder for request bodies: compact, with keys sorted so that equal values give equal
  /// bytes, and with `/` written unescaped, as the host writes it.
  public static func makeEncoder() -> JSONEncoder {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
    encoder.keyEncodingStrategy = .useDefaultKeys
    encoder.dateEncodingStrategy = .custom { date, target in
      try JSONCoding.encodeTime(date, to: target)
    }
    encoder.dataEncodingStrategy = .base64
    encoder.nonConformingFloatEncodingStrategy = .throw
    return encoder
  }

  /// A decoder for response bodies, reading what the host and ``makeEncoder()`` write.
  public static func makeDecoder() -> JSONDecoder {
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .useDefaultKeys
    decoder.dateDecodingStrategy = .custom { source in
      try JSONCoding.decodeTime(from: source)
    }
    decoder.dataDecodingStrategy = .base64
    decoder.nonConformingFloatDecodingStrategy = .throw
    return decoder
  }

  /// The host's form of `date`, rounded to the microsecond: `2026-12-01T10:30:00Z`, with a
  /// fraction of three digits (`.250`) or six (`.250125`) only when it is not zero. `nil` for a
  /// time outside the years 1 to 9999, which the host cannot represent.
  public static func formatTime(_ date: Date) -> String? {
    let scaled = (date.timeIntervalSince1970 * 1_000_000).rounded()
    guard scaled >= -62_135_596_800_000_000, scaled < 253_402_300_800_000_000 else { return nil }
    let micros = Int(scaled)
    let microsPerDay = 86_400_000_000
    var days = micros / microsPerDay
    var microOfDay = micros % microsPerDay
    if microOfDay < 0 {
      days -= 1
      microOfDay += microsPerDay
    }
    let civil = civilDate(daysSince1970: days)
    let hour = microOfDay / 3_600_000_000
    let minute = microOfDay / 60_000_000 % 60
    let second = microOfDay / 1_000_000 % 60
    let micro = microOfDay % 1_000_000
    var text = "\(digits(civil.year, 4))-\(digits(civil.month, 2))-\(digits(civil.day, 2))"
    text += "T\(digits(hour, 2)):\(digits(minute, 2)):\(digits(second, 2))"
    if micro % 1000 != 0 {
      text += "." + digits(micro, 6)
    } else if micro != 0 {
      text += "." + digits(micro / 1000, 3)
    }
    return text + "Z"
  }

  /// Reads a time in the form the host writes and accepts: `YYYY-MM-DDTHH:MM:SS`, then
  /// optionally `.` and one to six digits, then `Z`, as in `2026-12-01T10:30:28.002Z`. `nil`
  /// for any other text and for a date or time that does not exist.
  public static func parseTime(_ text: String) -> Date? {
    let bytes = Array(text.utf8)
    let fractionDigits = bytes.count - 21
    guard bytes.count == 20 || (1...6).contains(fractionDigits) else { return nil }
    // Each "0" of the pattern stands for one digit.
    var pattern = "0000-00-00T00:00:00"
    if fractionDigits > 0 {
      pattern += "." + String(repeating: "0", count: fractionDigits)
    }
    pattern += "Z"
    for (byte, expected) in zip(bytes, pattern.utf8) {
      if expected == UInt8(ascii: "0") {
        guard (UInt8(ascii: "0")...UInt8(ascii: "9")).contains(byte) else { return nil }
      } else {
        guard byte == expected else { return nil }
      }
    }
    func field(_ start: Int, _ count: Int) -> Int {
      bytes[start..<(start + count)].reduce(0) { $0 * 10 + Int($1 - UInt8(ascii: "0")) }
    }
    let (year, month, day) = (field(0, 4), field(5, 2), field(8, 2))
    let (hour, minute, second) = (field(11, 2), field(14, 2), field(17, 2))
    guard year >= 1, hour < 24, minute < 60, second < 60 else { return nil }
    // A month or day out of range lands on another date, so the round trip refuses it.
    let days = daysSince1970(year: year, month: month, day: day)
    let civil = civilDate(daysSince1970: days)
    guard civil.year == year, civil.month == month, civil.day == day else { return nil }
    var micro = 0
    if fractionDigits > 0 {
      micro = field(20, fractionDigits)
      for _ in fractionDigits..<6 {
        micro *= 10
      }
    }
    let micros = (((days * 24 + hour) * 60 + minute) * 60 + second) * 1_000_000 + micro
    return Date(timeIntervalSince1970: Double(micros) / 1_000_000)
  }

  private static func encodeTime(_ date: Date, to encoder: any Encoder) throws {
    guard let text = formatTime(date) else {
      let reason = "The time is outside the years 1 to 9999."
      let context = EncodingError.Context(codingPath: encoder.codingPath, debugDescription: reason)
      throw EncodingError.invalidValue(date, context)
    }
    var container = encoder.singleValueContainer()
    try container.encode(text)
  }

  private static func decodeTime(from decoder: any Decoder) throws -> Date {
    let container = try decoder.singleValueContainer()
    let text = try container.decode(String.self)
    guard let date = parseTime(text) else {
      let reason = "Expected a UTC time such as 2026-12-01T10:30:00Z, not \(text)."
      throw DecodingError.dataCorruptedError(in: container, debugDescription: reason)
    }
    return date
  }

  /// Days from 1970-01-01 to the given date of the proleptic Gregorian calendar.
  private static func daysSince1970(year: Int, month: Int, day: Int) -> Int {
    let marchYear = month <= 2 ? year - 1 : year
    let era = (marchYear >= 0 ? marchYear : marchYear - 399) / 400
    let yearOfEra = marchYear - era * 400
    let dayOfYear = (153 * (month > 2 ? month - 3 : month + 9) + 2) / 5 + day - 1
    let dayOfEra = yearOfEra * 365 + yearOfEra / 4 - yearOfEra / 100 + dayOfYear
    return era * 146097 + dayOfEra - 719468
  }

  /// The proleptic Gregorian date `days` days after 1970-01-01.
  private static func civilDate(daysSince1970 days: Int) -> (year: Int, month: Int, day: Int) {
    let shifted = days + 719468
    let era = (shifted >= 0 ? shifted : shifted - 146096) / 146097
    let dayOfEra = shifted - era * 146097
    let yearOfEra = (dayOfEra - dayOfEra / 1460 + dayOfEra / 36524 - dayOfEra / 146096) / 365
    let dayOfYear = dayOfEra - (365 * yearOfEra + yearOfEra / 4 - yearOfEra / 100)
    let marchMonth = (5 * dayOfYear + 2) / 153
    let day = dayOfYear - (153 * marchMonth + 2) / 5 + 1
    let month = marchMonth < 10 ? marchMonth + 3 : marchMonth - 9
    let year = yearOfEra + era * 400 + (month <= 2 ? 1 : 0)
    return (year, month, day)
  }

  /// `value` in decimal, left-padded with zeros to `width` digits.
  private static func digits(_ value: Int, _ width: Int) -> String {
    let text = String(value)
    return String(repeating: "0", count: max(0, width - text.count)) + text
  }
}

/// The monitor protocol's version, `v` in every body. It is must-understand: decoding refuses any
/// value but ``current``, so a body of another version is refused whole.
public struct ProtocolVersion: Codable, Hashable, Sendable {
  /// Version 1, the only one this build speaks.
  public static let current = ProtocolVersion(number: 1)

  /// The version's number.
  public let number: Int

  private init(number: Int) {
    self.number = number
  }

  /// Reads the version, refusing any but ``current``.
  public init(from decoder: any Decoder) throws {
    let container = try decoder.singleValueContainer()
    let number = try container.decode(Int.self)
    guard number == ProtocolVersion.current.number else {
      let reason = "Protocol version \(number) is not \(ProtocolVersion.current.number)."
      throw DecodingError.dataCorruptedError(in: container, debugDescription: reason)
    }
    self.number = number
  }

  /// Writes the version's number.
  public func encode(to encoder: any Encoder) throws {
    var container = encoder.singleValueContainer()
    try container.encode(number)
  }
}

/// A key that every message carries and whose value may be `null`: a missing key fails the
/// message, `null` reads as `nil`, and `nil` is written as `null`.
///
/// A synthesized optional reads a missing key as `nil` and leaves out a `nil` key when writing,
/// which is laxer than the host and does not write back what the host wrote.
@propertyWrapper
public struct Nullable<Value> {
  /// The value, `nil` for `null`.
  public var wrappedValue: Value?

  /// Wraps `wrappedValue`.
  public init(wrappedValue: Value?) {
    self.wrappedValue = wrappedValue
  }
}

extension Nullable: Decodable where Value: Decodable {
  /// Reads `null` as `nil`, and any other value as `Value`.
  public init(from decoder: any Decoder) throws {
    let container = try decoder.singleValueContainer()
    if container.decodeNil() {
      wrappedValue = nil
    } else {
      wrappedValue = try container.decode(Value.self)
    }
  }
}

extension Nullable: Encodable where Value: Encodable {
  /// Writes `nil` as `null`.
  public func encode(to encoder: any Encoder) throws {
    var container = encoder.singleValueContainer()
    if let value = wrappedValue {
      try container.encode(value)
    } else {
      try container.encodeNil()
    }
  }
}

extension Nullable: Equatable where Value: Equatable {}

extension Nullable: Hashable where Value: Hashable {}

extension Nullable: Sendable where Value: Sendable {}

/// A value of a display-only set that a later host may extend. A value this build does not know
/// is kept as its text, shown as a label and written back unchanged.
public enum OpenValue<Known: RawRepresentable & Hashable & Sendable>: Hashable, Sendable
where Known.RawValue == String {
  /// A value this build knows.
  case known(Known)
  /// A value this build does not know, by its text.
  case unknown(String)

  /// The value whose text is `rawValue`: ``known(_:)`` when this build knows it.
  public init(rawValue: String) {
    if let value = Known(rawValue: rawValue) {
      self = .known(value)
    } else {
      self = .unknown(rawValue)
    }
  }

  /// The value's text, as the host wrote it.
  public var rawValue: String {
    switch self {
    case .known(let value):
      return value.rawValue
    case .unknown(let text):
      return text
    }
  }
}

extension OpenValue: Codable {
  /// Reads the value's text; a text this build does not know becomes ``unknown(_:)``.
  public init(from decoder: any Decoder) throws {
    let container = try decoder.singleValueContainer()
    self.init(rawValue: try container.decode(String.self))
  }

  /// Writes the value's text.
  public func encode(to encoder: any Encoder) throws {
    var container = encoder.singleValueContainer()
    try container.encode(rawValue)
  }
}

/// Any JSON value, kept as it was read: the free JSON a message carries through (a task event's
/// `payload`, a Codex request's `params`), and the form in which two documents are compared.
///
/// `true` and `1` stay apart, since a boolean is read before a number. A number that is an
/// integer in `Int`'s range is an ``integer(_:)``, and any other number a ``double(_:)``.
public enum JSONValue: Hashable, Sendable {
  /// `null`.
  case null
  /// `true` or `false`.
  case bool(Bool)
  /// A number that is an integer in `Int`'s range.
  case integer(Int)
  /// Any other finite number.
  case double(Double)
  /// A string.
  case string(String)
  /// An array, in order.
  case array([JSONValue])
  /// An object, by key.
  case object([String: JSONValue])
}

extension JSONValue: Codable {
  /// Reads any JSON value.
  public init(from decoder: any Decoder) throws {
    let container = try decoder.singleValueContainer()
    if container.decodeNil() {
      self = .null
    } else if let value = try? container.decode(Bool.self) {
      self = .bool(value)
    } else if let value = try? container.decode(Int.self) {
      self = .integer(value)
    } else if let value = try? container.decode(Double.self) {
      self = .double(value)
    } else if let value = try? container.decode(String.self) {
      self = .string(value)
    } else if let value = try? container.decode([JSONValue].self) {
      self = .array(value)
    } else {
      self = .object(try container.decode([String: JSONValue].self))
    }
  }

  /// Writes the value back as it was read.
  public func encode(to encoder: any Encoder) throws {
    var container = encoder.singleValueContainer()
    switch self {
    case .null:
      try container.encodeNil()
    case .bool(let value):
      try container.encode(value)
    case .integer(let value):
      try container.encode(value)
    case .double(let value):
      try container.encode(value)
    case .string(let value):
      try container.encode(value)
    case .array(let value):
      try container.encode(value)
    case .object(let value):
      try container.encode(value)
    }
  }
}
