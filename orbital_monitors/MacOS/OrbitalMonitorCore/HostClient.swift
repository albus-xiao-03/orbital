import Foundation

#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// A response as received: its status, its headers and the exact bytes of its body.
public struct HostResponse: Hashable, Sendable {
  /// The HTTP status.
  public let status: Int

  /// The response's headers, as the transport read them.
  public let headers: [String: String]

  /// The body's exact bytes.
  public let body: Data

  /// A response with `status`, `headers` and `body`.
  public init(status: Int, headers: [String: String], body: Data) {
    self.status = status
    self.headers = headers
    self.body = body
  }
}

/// Sends one request to the host and returns its response.
public protocol HostTransport: Sendable {
  /// Sends `request` and returns the response, whatever its status.
  ///
  /// - Throws: An error when no response arrives.
  func send(_ request: URLRequest) async throws -> HostResponse
}

/// A transport over its own `URLSession`: no proxy, cache, cookie or stored credential, and no
/// redirect followed.
public final class URLSessionTransport: HostTransport, @unchecked Sendable {
  // Unchecked: the one stored property is a constant, and `URLSession` is safe to share.
  private let session: URLSession

  /// A transport keeping at most `maximumConnections` connections to the host, waiting at most
  /// `timeout` seconds for data.
  public init(maximumConnections: Int, timeout: TimeInterval) {
    let configuration = URLSessionConfiguration.ephemeral
    configuration.connectionProxyDictionary = [:]
    configuration.requestCachePolicy = .reloadIgnoringLocalAndRemoteCacheData
    configuration.urlCache = nil
    configuration.httpCookieStorage = nil
    configuration.httpShouldSetCookies = false
    configuration.urlCredentialStorage = nil
    configuration.httpMaximumConnectionsPerHost = maximumConnections
    configuration.timeoutIntervalForRequest = timeout
    session = URLSession(
      configuration: configuration,
      delegate: RedirectRefusal(),
      delegateQueue: nil
    )
  }

  deinit {
    session.finishTasksAndInvalidate()
  }

  public func send(_ request: URLRequest) async throws -> HostResponse {
    let (body, response) = try await session.data(for: request)
    guard let http = response as? HTTPURLResponse else {
      throw URLError(.badServerResponse)
    }
    var headers: [String: String] = [:]
    for (name, value) in http.allHeaderFields {
      if let name = name as? String, let value = value as? String {
        headers[name] = value
      }
    }
    return HostResponse(status: http.statusCode, headers: headers, body: body)
  }
}

/// Answers every redirect with its own response, which then fails verification.
private final class RedirectRefusal: NSObject, URLSessionTaskDelegate, Sendable {
  func urlSession(
    _ session: URLSession,
    task: URLSessionTask,
    willPerformHTTPRedirection response: HTTPURLResponse,
    newRequest request: URLRequest,
    completionHandler: @escaping @Sendable (URLRequest?) -> Void
  ) {
    completionHandler(nil)
  }
}

/// A verified answer: its status, the host instance that sent it, and its message.
public struct HostReply<Message: Sendable>: Sendable {
  /// The HTTP status.
  public let status: Int

  /// The host service instance that answered; it changes when the host restarts.
  public let hostInstanceID: String

  /// The answer's message.
  public let message: Message
}

extension HostReply: Equatable where Message: Equatable {}

extension HostReply: Hashable where Message: Hashable {}

/// A verified refusal: the error body of an answer outside the route's success statuses.
public struct HostRefusal: Hashable, Sendable {
  /// The HTTP status.
  public let status: Int

  /// The error's code. A code a later host adds is read as `OpenValue.unknown`.
  public let code: OpenValue<ErrorCode>

  /// The host's message, for display.
  public let message: String

  /// The task the refusal concerns, if any.
  public let taskID: String?

  /// What refines the code, if anything.
  public let reason: String?
}

/// Why a call to the host gave no message.
public enum HostClientError: Error, Hashable, Sendable, CustomStringConvertible {
  /// The request could not be built, for the reason given; nothing was sent.
  case unsendable(String)

  /// No response arrived, for the reason given.
  case unreachable(String)

  /// A response arrived whose signature does not verify: nothing in it is used.
  case unverified(status: Int)

  /// A verified response speaks another protocol version.
  case protocolMismatch(version: Int)

  /// A verified response is not what the protocol promises, for the reason given.
  case malformed(status: Int, detail: String)

  /// The host refused the request.
  case refused(HostRefusal, hostInstanceID: String)

  public var description: String {
    switch self {
    case .unsendable(let reason):
      return "The request was not sent: \(reason)"
    case .unreachable(let reason):
      return "The host is unreachable: \(reason)"
    case .unverified(let status):
      return "The host's answer (status \(status)) is not verified; check the monitor key."
    case .protocolMismatch(let version):
      return "The host speaks protocol version \(version); this app speaks version 1."
    case .malformed(let status, let detail):
      return "The host's answer (status \(status)) is malformed: \(detail)"
    case .refused(let refusal, _):
      return "The host refused the request (\(refusal.code.rawValue)): \(refusal.message)"
    }
  }
}

/// The calls to the host's monitor interface.
///
/// Every request is signed and every response verified before its body is read. Every verified
/// body must carry protocol version 1 and the host instance's id. Channel reads and terminal
/// output reads, the long-polls, use their own transport, so that no command or other short
/// request waits behind one.
public struct HostClient: Sendable {
  /// The host's monitor address unless configured otherwise.
  public static let defaultAddress = "127.0.0.1:8770"

  /// The longest a channel read or a terminal's output read may wait, in seconds.
  public static let longestWait = 25

  /// The largest offset a terminal's output read may name: 2^53, the host's bound.
  public static let largestOffset = 1 << 53

  private let origin: String
  private let signing: RequestSigning
  private let channelTransport: any HostTransport
  private let commandTransport: any HostTransport

  /// A client of the host at `address` (`host:port`), with the given transports: channel reads
  /// and terminal output reads on `channelTransport`, every other call on `commandTransport`.
  ///
  /// - Throws: ``HostClientError/unsendable(_:)`` when `address` is not `host:port`.
  public init(
    address: String,
    signing: RequestSigning,
    channelTransport: any HostTransport,
    commandTransport: any HostTransport
  ) throws {
    let origin = "http://\(address)"
    guard let components = URLComponents(string: origin + "/"),
      components.scheme == "http", let host = components.host, !host.isEmpty,
      components.port != nil, components.percentEncodedPath == "/",
      components.user == nil, components.password == nil,
      components.query == nil, components.fragment == nil
    else {
      throw HostClientError.unsendable("the host address must be host:port, not \(address)")
    }
    self.origin = origin
    self.signing = signing
    self.channelTransport = channelTransport
    self.commandTransport = commandTransport
  }

  /// A client of the host at `address` over two `URLSession` transports.
  ///
  /// - Throws: ``HostClientError/unsendable(_:)`` when `address` is not `host:port`.
  public init(address: String = HostClient.defaultAddress, signing: RequestSigning) throws {
    try self.init(
      address: address,
      signing: signing,
      channelTransport: URLSessionTransport(
        maximumConnections: 8,
        timeout: TimeInterval(Self.longestWait + 15)
      ),
      commandTransport: URLSessionTransport(maximumConnections: 4, timeout: 15)
    )
  }

  /// The host's hello: its versions, capabilities and machine.
  public func hello() async throws -> HostReply<Hello> {
    try await exchange("GET", "/m1/hello", on: commandTransport, accepting: [200])
  }

  /// The host's current state, with the cursor of each channel.
  public func snapshot() async throws -> HostReply<Snapshot> {
    try await exchange("GET", "/m1/snapshot", on: commandTransport, accepting: [200])
  }

  /// The page of `channel` after `cursor`, from its start without one, waiting up to `wait`
  /// seconds for an item.
  ///
  /// - Throws: ``HostClientError/unsendable(_:)`` for a wait outside 0 to 25 seconds, or a cursor
  ///   that is empty or holds a character other than a letter, a digit, `-`, `.`, `_` or `~`.
  public func page(
    of channel: Channel,
    after cursor: String?,
    wait: Int
  ) async throws -> HostReply<ChannelPage> {
    guard (0...Self.longestWait).contains(wait) else {
      throw HostClientError.unsendable("a channel read waits 0 to 25 seconds, not \(wait)")
    }
    var query: [(String, String)] = []
    if let cursor {
      query.append(("cursor", cursor))
    }
    query.append(("wait", String(wait)))
    let target = try Self.target(["m1", "channels", channel.rawValue], query: query)
    return try await exchange(
      "GET",
      target,
      on: channelTransport,
      accepting: [200],
      timeout: TimeInterval(wait + 15)
    )
  }

  /// Sends a command request's exact bytes; signed afresh on every call, so a retry may send
  /// the same bytes again.
  ///
  /// The reply's status is `202` when this request recorded the command, and `200` when the
  /// host already holds a request with the same id and the same content.
  public func submitCommand(_ body: Data) async throws -> HostReply<CommandOutcome> {
    try await exchange(
      "POST", "/m1/commands", body: body, on: commandTransport, accepting: [200, 202])
  }

  /// The outcome of the command request `requestID`.
  ///
  /// A `request_not_found` refusal says only that this host has no record of the request, not
  /// whether it was applied.
  public func outcome(of requestID: String) async throws -> HostReply<CommandOutcome> {
    let target = try Self.target(["m1", "commands", requestID], query: [])
    return try await exchange("GET", target, on: commandTransport, accepting: [200])
  }

  /// The output of terminal `terminalID` from `offset`, waiting up to `wait` seconds for a byte at
  /// or after it (plan R3 6.1).
  ///
  /// The chunk starts at `offset`, or, when `gap` is true, after it: the bytes before it have
  /// expired, and its screen snapshot stands for them. Offsets count from the terminal's first
  /// byte and never restart. Read on the channel transport, as a long-poll.
  ///
  /// - Throws: ``HostClientError/unsendable(_:)`` for a terminal id that is not a canonical,
  ///   lowercase UUID, an offset outside 0 to 2^53, or a wait outside 0 to 25 seconds.
  public func terminalOutput(
    id terminalID: String,
    offset: Int,
    wait: Int
  ) async throws -> HostReply<TerminalChunk> {
    try Self.checkTerminal(terminalID)
    guard (0...Self.largestOffset).contains(offset) else {
      throw HostClientError.unsendable("a terminal's offset is 0 to 2^53, not \(offset)")
    }
    guard (0...Self.longestWait).contains(wait) else {
      throw HostClientError.unsendable("a terminal read waits 0 to 25 seconds, not \(wait)")
    }
    let target = try Self.target(
      ["m1", "terminals", terminalID, "output"],
      query: [("offset", String(offset)), ("wait", String(wait))]
    )
    return try await exchange(
      "GET",
      target,
      on: channelTransport,
      accepting: [200],
      timeout: TimeInterval(wait + 15)
    )
  }

  /// The screen of terminal `terminalID` as one snapshot, and the offset in its output that the
  /// snapshot reproduces (plan R3 6.1).
  ///
  /// - Throws: ``HostClientError/unsendable(_:)`` for a terminal id that is not a canonical,
  ///   lowercase UUID.
  public func terminalScreen(id terminalID: String) async throws -> HostReply<ScreenState> {
    try Self.checkTerminal(terminalID)
    let target = try Self.target(["m1", "terminals", terminalID, "screen"], query: [])
    return try await exchange("GET", target, on: commandTransport, accepting: [200])
  }

  /// Refuses a terminal id the host could not have given: one that is not a canonical,
  /// lowercase UUID.
  private static func checkTerminal(_ terminalID: String) throws {
    guard isCanonicalUUID(terminalID) else {
      throw HostClientError.unsendable(
        "\(terminalID.debugDescription) is not a canonical, lowercase UUID"
      )
    }
  }

  /// One signed exchange: the answer's message for a status in `statuses`, else its refusal.
  private func exchange<Message: Decodable & Sendable>(
    _ method: String,
    _ target: String,
    body: Data = Data(),
    on transport: any HostTransport,
    accepting statuses: Set<Int>,
    timeout: TimeInterval = 15
  ) async throws -> HostReply<Message> {
    guard let url = URL(string: origin + target) else {
      throw HostClientError.unsendable("\(target) is not a request-target")
    }
    let signed = signing.sign(method: method, target: target, body: body)
    var request = URLRequest(url: url, timeoutInterval: timeout)
    request.httpMethod = method
    for (name, value) in signed.headers {
      request.setValue(value, forHTTPHeaderField: name)
    }
    request.setValue("application/json", forHTTPHeaderField: "Accept")
    if method == "POST" {
      request.setValue("application/json; charset=utf-8", forHTTPHeaderField: "Content-Type")
      request.httpBody = body
    }
    let response: HostResponse
    do {
      response = try await transport.send(request)
    } catch {
      if error is CancellationError || Task.isCancelled {
        throw CancellationError()
      }
      throw HostClientError.unreachable(String(describing: error))
    }
    guard
      signing.verifyResponse(
        to: signed,
        status: response.status,
        body: response.body,
        headers: response.headers
      )
    else {
      throw HostClientError.unverified(status: response.status)
    }
    let decoder = JSONCoding.makeDecoder()
    let hostInstanceID = try Self.readEnvelope(response, decoder: decoder)
    guard statuses.contains(response.status) else {
      throw HostClientError.refused(
        try Self.readRefusal(response, decoder: decoder),
        hostInstanceID: hostInstanceID
      )
    }
    do {
      let message = try decoder.decode(Message.self, from: response.body)
      return HostReply(status: response.status, hostInstanceID: hostInstanceID, message: message)
    } catch {
      throw HostClientError.malformed(status: response.status, detail: String(describing: error))
    }
  }

  /// The origin-form request-target of `segments` and `query`, each part checked to need no
  /// percent-encoding, and the target checked to survive a round trip through `URLComponents`.
  static func target(_ segments: [String], query: [(String, String)]) throws -> String {
    for part in segments + query.flatMap({ [$0.0, $0.1] }) {
      guard isUnreserved(part) else {
        throw HostClientError.unsendable(
          "\(part.debugDescription) is not made of letters, digits, -, ., _ and ~ only"
        )
      }
    }
    let path = "/" + segments.joined(separator: "/")
    let target =
      query.isEmpty ? path : path + "?" + query.map { "\($0.0)=\($0.1)" }.joined(separator: "&")
    guard let components = URLComponents(string: "http://host" + target),
      components.percentEncodedPath + (components.percentEncodedQuery.map { "?" + $0 } ?? "")
        == target
    else {
      throw HostClientError.unsendable("\(target) does not survive URL parsing")
    }
    return target
  }

  /// Whether `text` is non-empty and made only of URI unreserved characters.
  static func isUnreserved(_ text: String) -> Bool {
    !text.isEmpty
      && text.utf8.allSatisfy { byte in
        (UInt8(ascii: "A")...UInt8(ascii: "Z")).contains(byte)
          || (UInt8(ascii: "a")...UInt8(ascii: "z")).contains(byte)
          || (UInt8(ascii: "0")...UInt8(ascii: "9")).contains(byte)
          || byte == UInt8(ascii: "-") || byte == UInt8(ascii: ".")
          || byte == UInt8(ascii: "_") || byte == UInt8(ascii: "~")
      }
  }

  /// Whether `text` is a canonical, lowercase UUID: versions 1 to 8, the standard variant.
  static func isCanonicalUUID(_ text: String) -> Bool {
    let bytes = Array(text.utf8)
    guard bytes.count == 36 else { return false }
    for (index, byte) in bytes.enumerated() {
      switch index {
      case 8, 13, 18, 23:
        guard byte == UInt8(ascii: "-") else { return false }
      case 14:
        guard (UInt8(ascii: "1")...UInt8(ascii: "8")).contains(byte) else { return false }
      case 19:
        guard
          [UInt8(ascii: "8"), UInt8(ascii: "9"), UInt8(ascii: "a"), UInt8(ascii: "b")]
            .contains(byte)
        else { return false }
      default:
        guard
          (UInt8(ascii: "0")...UInt8(ascii: "9")).contains(byte)
            || (UInt8(ascii: "a")...UInt8(ascii: "f")).contains(byte)
        else { return false }
      }
    }
    return true
  }

  /// The `host_instance_id` of a verified body whose `v` is 1.
  private static func readEnvelope(
    _ response: HostResponse,
    decoder: JSONDecoder
  ) throws -> String {
    let envelope: Envelope
    do {
      envelope = try decoder.decode(Envelope.self, from: response.body)
    } catch {
      throw HostClientError.malformed(
        status: response.status,
        detail: "no v and host_instance_id: \(error)"
      )
    }
    guard envelope.version == ProtocolVersion.current.number else {
      throw HostClientError.protocolMismatch(version: envelope.version)
    }
    guard isCanonicalUUID(envelope.hostInstanceID) else {
      throw HostClientError.malformed(
        status: response.status,
        detail: "host_instance_id is not a canonical, lowercase UUID"
      )
    }
    return envelope.hostInstanceID
  }

  /// The refusal in a verified error body.
  private static func readRefusal(
    _ response: HostResponse,
    decoder: JSONDecoder
  ) throws -> HostRefusal {
    let body: RefusalBody
    do {
      body = try decoder.decode(RefusalBody.self, from: response.body)
    } catch {
      throw HostClientError.malformed(
        status: response.status,
        detail: "an error body without error.code and error.message: \(error)"
      )
    }
    return HostRefusal(
      status: response.status,
      code: body.error.code,
      message: body.error.message,
      taskID: body.taskID,
      reason: body.reason
    )
  }
}

/// The two keys every response body starts with.
private struct Envelope: Decodable {
  let version: Int
  let hostInstanceID: String

  enum CodingKeys: String, CodingKey {
    case version = "v"
    case hostInstanceID = "host_instance_id"
  }
}

/// An error body: `error` with its code and message, the task it concerns, and a reason.
private struct RefusalBody: Decodable {
  struct Detail: Decodable {
    let code: OpenValue<ErrorCode>
    let message: String
  }

  let error: Detail
  let taskID: String?
  let reason: String?

  enum CodingKeys: String, CodingKey {
    case error
    case taskID = "task_id"
    case reason
  }
}
