import Foundation

/// SHA-256 and HMAC-SHA256, supplied to the core from outside it.
///
/// The core holds no cryptography of its own: the app implements this protocol with CryptoKit.
public protocol SigningPrimitives: Sendable {
  /// The 32-byte SHA-256 digest of `data`.
  func sha256(_ data: Data) -> Data

  /// The 32-byte HMAC-SHA256 of `message` under `key`.
  func hmacSHA256(key: Data, message: Data) -> Data
}

/// Why a monitor key was refused.
public enum MonitorKeyError: Error, Hashable, Sendable, CustomStringConvertible {
  /// The text is not base64url, with or without padding.
  case notBase64URL

  /// The key holds fewer than 32 bytes.
  case tooShort(byteCount: Int)

  public var description: String {
    switch self {
    case .notBase64URL:
      return "The monitor key must be base64url text, padding optional."
    case .tooShort(let byteCount):
      return "The monitor key holds \(byteCount) bytes; it must hold at least 32."
    }
  }
}

/// The key the app and the host share, at least 32 bytes long.
///
/// Its bytes never appear in a description.
public struct MonitorKey: Sendable, CustomStringConvertible, CustomDebugStringConvertible {
  /// The fewest bytes a key may hold.
  public static let minimumByteCount = 32

  /// The raw key bytes.
  public let bytes: Data

  /// A key from its raw bytes.
  ///
  /// - Throws: ``MonitorKeyError/tooShort(byteCount:)`` for fewer than 32 bytes.
  public init(bytes: Data) throws {
    guard bytes.count >= Self.minimumByteCount else {
      throw MonitorKeyError.tooShort(byteCount: bytes.count)
    }
    self.bytes = bytes
  }

  /// A key from its text form: base64url, padding optional, surrounding white space ignored.
  ///
  /// The text is read as the host reads every shared key: letters, digits, `-` and `_`, then at
  /// most two `=`, with the padding recomputed. Bits left over after the last whole byte are
  /// ignored.
  ///
  /// - Throws: ``MonitorKeyError/notBase64URL`` for other text, and
  ///   ``MonitorKeyError/tooShort(byteCount:)`` for fewer than 32 bytes.
  public init(text: String) throws {
    let candidate = Array(stripped(text).utf8)
    let padding = candidate.reversed().prefix { $0 == UInt8(ascii: "=") }.count
    let digits = candidate.dropLast(padding)
    guard padding <= 2, !digits.isEmpty, digits.count % 4 != 1,
      let bytes = Self.decodeBase64URL(digits)
    else {
      throw MonitorKeyError.notBase64URL
    }
    try self.init(bytes: bytes)
  }

  public var description: String { "MonitorKey(<redacted>)" }

  public var debugDescription: String { description }

  /// The bytes of base64url digits, or `nil` if one is outside the alphabet.
  private static func decodeBase64URL(_ digits: ArraySlice<UInt8>) -> Data? {
    var bytes: [UInt8] = []
    bytes.reserveCapacity(digits.count * 3 / 4)
    var buffer: UInt32 = 0
    var bitCount = 0
    for digit in digits {
      guard let value = base64URLValue(digit) else { return nil }
      buffer = (buffer << 6) | value
      bitCount += 6
      if bitCount >= 8 {
        bitCount -= 8
        bytes.append(UInt8(truncatingIfNeeded: buffer >> UInt32(bitCount)))
        buffer &= (1 << UInt32(bitCount)) - 1
      }
    }
    return Data(bytes)
  }

  /// The six-bit value of one base64url digit, or `nil` outside the alphabet.
  private static func base64URLValue(_ digit: UInt8) -> UInt32? {
    switch digit {
    case UInt8(ascii: "A")...UInt8(ascii: "Z"): return UInt32(digit - UInt8(ascii: "A"))
    case UInt8(ascii: "a")...UInt8(ascii: "z"): return UInt32(digit - UInt8(ascii: "a")) + 26
    case UInt8(ascii: "0")...UInt8(ascii: "9"): return UInt32(digit - UInt8(ascii: "0")) + 52
    case UInt8(ascii: "-"): return 62
    case UInt8(ascii: "_"): return 63
    default: return nil
    }
  }
}

/// A request's authentication headers, kept to verify its response.
public struct SignedRequest: Hashable, Sendable {
  /// The method on the request line, such as `GET`.
  public let method: String

  /// The request-target on the request line: the percent-encoded path, and the query if any.
  public let target: String

  /// Unix seconds when the request was signed, as decimal digits.
  public let timestamp: String

  /// 32 lowercase hexadecimal characters, never reused.
  public let nonce: String

  /// The request's signature, 64 lowercase hexadecimal characters.
  public let signature: String

  /// The four headers the request carries.
  public var headers: [String: String] {
    [
      RequestSigning.protocolHeader: RequestSigning.protocolVersion,
      RequestSigning.timestampHeader: timestamp,
      RequestSigning.nonceHeader: nonce,
      RequestSigning.signatureHeader: signature,
    ]
  }
}

/// The host's request signing, ORBITAL-HMAC-SHA256 version 1, under the monitor key.
///
/// Every request carries a timestamp, a fresh nonce and an HMAC over its method, target and body
/// digest. Every response is verified, over its status and the exact bytes received, before its
/// body is decoded: a response that fails is never read.
public struct RequestSigning: Sendable {
  /// The scheme's name, the first line of every canonical string.
  public static let scheme = "ORBITAL-HMAC-SHA256"

  /// The scheme's version, the second line of every canonical string.
  public static let protocolVersion = "1"

  /// The header carrying the scheme's version.
  public static let protocolHeader = "X-Orbital-Protocol"

  /// The header carrying the request's Unix seconds.
  public static let timestampHeader = "X-Orbital-Timestamp"

  /// The header carrying the request's nonce.
  public static let nonceHeader = "X-Orbital-Nonce"

  /// The header carrying the signature, on requests and responses.
  public static let signatureHeader = "X-Orbital-Signature"

  /// The random bytes in one nonce.
  public static let nonceByteCount = 16

  private let key: MonitorKey
  private let primitives: any SigningPrimitives
  private let clock: @Sendable () -> Date

  /// Signing under `key`, with `primitives` for the hashes and `clock` for the timestamps.
  public init(
    key: MonitorKey,
    primitives: any SigningPrimitives,
    clock: @escaping @Sendable () -> Date = { Date() }
  ) {
    self.key = key
    self.primitives = primitives
    self.clock = clock
  }

  /// The lowercase hexadecimal SHA-256 of `body`.
  public func bodyDigest(_ body: Data) -> String {
    Self.hex(primitives.sha256(body))
  }

  /// The text signed for a request: eight lines joined by line feeds, with no final line feed.
  public func requestString(
    method: String,
    target: String,
    timestamp: String,
    nonce: String,
    body: Data
  ) -> String {
    let fields = [Self.scheme, Self.protocolVersion, "request", method, target, timestamp, nonce]
    return (fields + [bodyDigest(body)]).joined(separator: "\n")
  }

  /// The text signed for a response, bound to its request's method, target and nonce.
  public func responseString(
    method: String,
    target: String,
    nonce: String,
    status: Int,
    body: Data
  ) -> String {
    let fields = [
      Self.scheme, Self.protocolVersion, "response", method, target, nonce, String(status),
    ]
    return (fields + [bodyDigest(body)]).joined(separator: "\n")
  }

  /// The lowercase hexadecimal HMAC-SHA256 of `canonical`'s UTF-8 bytes under the key.
  public func signature(of canonical: String) -> String {
    Self.hex(primitives.hmacSHA256(key: key.bytes, message: Data(canonical.utf8)))
  }

  /// Signs a request now, with a fresh nonce.
  ///
  /// `target` must be exactly what the request line carries, and `body` exactly the bytes sent;
  /// a request without a body signs empty data. A retried request is signed again.
  public func sign(method: String, target: String, body: Data) -> SignedRequest {
    let seconds = Int(clock().timeIntervalSince1970.rounded(.towardZero))
    return sign(
      method: method,
      target: target,
      body: body,
      timestamp: String(seconds),
      nonce: Self.makeNonce()
    )
  }

  /// Signs a request with the given timestamp and nonce.
  public func sign(
    method: String,
    target: String,
    body: Data,
    timestamp: String,
    nonce: String
  ) -> SignedRequest {
    let canonical = requestString(
      method: method,
      target: target,
      timestamp: timestamp,
      nonce: nonce,
      body: body
    )
    return SignedRequest(
      method: method,
      target: target,
      timestamp: timestamp,
      nonce: nonce,
      signature: signature(of: canonical)
    )
  }

  /// Whether a response's signature verifies for `request` and `status` over `body`.
  ///
  /// `body` is the exact bytes received. The signature header is found whatever the case of its
  /// name, and must appear once, as 64 lowercase hexadecimal characters.
  public func verifyResponse(
    to request: SignedRequest,
    status: Int,
    body: Data,
    headers: [String: String]
  ) -> Bool {
    guard let given = Self.headerValue(headers, named: Self.signatureHeader),
      Self.isLowercaseHex(given, count: 64)
    else {
      return false
    }
    let expected = signature(
      of: responseString(
        method: request.method,
        target: request.target,
        nonce: request.nonce,
        status: status,
        body: body
      )
    )
    return Self.constantTimeEqual(expected, given)
  }

  /// A fresh nonce: 16 bytes from the system's secure generator, as lowercase hexadecimal.
  public static func makeNonce() -> String {
    var generator = SystemRandomNumberGenerator()
    var bytes = [UInt8](repeating: 0, count: nonceByteCount)
    for index in bytes.indices {
      bytes[index] = generator.next()
    }
    return hex(Data(bytes))
  }

  /// The value of the one header named `name`, compared without case, white space stripped;
  /// `nil` if none or several match.
  static func headerValue(_ headers: [String: String], named name: String) -> String? {
    let wanted = asciiLowercased(name)
    let matches = headers.filter { asciiLowercased($0.key) == wanted }
    guard matches.count == 1, let value = matches.first?.value else { return nil }
    return stripped(value)
  }

  /// `data` as lowercase hexadecimal.
  static func hex(_ data: Data) -> String {
    let digits = Array("0123456789abcdef".utf8)
    var text: [UInt8] = []
    text.reserveCapacity(data.count * 2)
    for byte in data {
      text.append(digits[Int(byte >> 4)])
      text.append(digits[Int(byte & 0x0F)])
    }
    return String(decoding: text, as: UTF8.self)
  }

  /// Whether `text` is exactly `count` lowercase hexadecimal characters.
  static func isLowercaseHex(_ text: String, count: Int) -> Bool {
    text.utf8.count == count
      && text.utf8.allSatisfy {
        (UInt8(ascii: "0")...UInt8(ascii: "9")).contains($0)
          || (UInt8(ascii: "a")...UInt8(ascii: "f")).contains($0)
      }
  }

  /// Whether two strings hold the same bytes, in time that depends only on their lengths.
  static func constantTimeEqual(_ left: String, _ right: String) -> Bool {
    let leftBytes = Array(left.utf8)
    let rightBytes = Array(right.utf8)
    guard leftBytes.count == rightBytes.count else { return false }
    var difference: UInt8 = 0
    for (leftByte, rightByte) in zip(leftBytes, rightBytes) {
      difference |= leftByte ^ rightByte
    }
    return difference == 0
  }

  private static func asciiLowercased(_ text: String) -> [UInt8] {
    text.utf8.map { (UInt8(ascii: "A")...UInt8(ascii: "Z")).contains($0) ? $0 | 0x20 : $0 }
  }
}

/// `text` without the leading and trailing white space the host strips from keys and headers:
/// Unicode white space, and U+001C to U+001F.
private func stripped(_ text: String) -> String {
  func isStripped(_ scalar: Unicode.Scalar) -> Bool {
    scalar.properties.isWhitespace || (0x1C...0x1F).contains(scalar.value)
  }
  let scalars = text.unicodeScalars
  guard let first = scalars.firstIndex(where: { !isStripped($0) }),
    let last = scalars.lastIndex(where: { !isStripped($0) })
  else {
    return ""
  }
  return String(String.UnicodeScalarView(scalars[first...last]))
}
