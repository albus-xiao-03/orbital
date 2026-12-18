import Foundation

/// The two calls the command ledger makes to the host.
public protocol CommandService: Sendable {
  /// Sends a command request's exact bytes; see ``HostClient/submitCommand(_:)``.
  func submitCommand(_ body: Data) async throws -> HostReply<CommandOutcome>

  /// Reads a command's outcome; see ``HostClient/outcome(of:)``.
  func outcome(of requestID: String) async throws -> HostReply<CommandOutcome>
}

extension HostClient: CommandService {}

extension CommandState {
  /// The states a command in this state may move to, as the host moves them.
  public var nextStates: Set<CommandState> {
    switch self {
    case .queued: return [.denied, .committed]
    case .committed: return [.applied, .notApplied, .applicationUnknown]
    case .applicationUnknown: return [.applied, .notApplied]
    case .denied, .applied, .notApplied: return []
    }
  }

  /// Whether a command never leaves this state.
  public var isFinal: Bool { nextStates.isEmpty }

  /// Whether a command in this state can later be in `state`, after one move or more.
  public func precedes(_ state: CommandState) -> Bool {
    var reached = nextStates
    var frontier = Array(nextStates)
    while let next = frontier.popLast() {
      for following in next.nextStates where reached.insert(following).inserted {
        frontier.append(following)
      }
    }
    return reached.contains(state)
  }
}

/// One command the app sent, as far as the app knows it.
public struct LedgerEntry: Hashable, Sendable {
  /// Where a request stands with the host.
  public enum Delivery: Hashable, Sendable {
    /// Sent, with no verified answer yet; a reconciliation sends it again, byte for byte.
    case unanswered

    /// The host holds the request; ``LedgerEntry/outcome`` is the latest state seen.
    case recorded

    /// The host refused the request, so it was never recorded.
    case refused(HostRefusal)

    /// The host recorded the request once but has no record of it now. That says nothing of
    /// whether it was applied.
    case notRecorded
  }

  /// The request's id, which the ledger chose.
  public let requestID: String

  /// The command.
  public let command: CommandName

  /// The request's exact bytes, sent on every attempt.
  public let body: Data

  /// Where the request stands with the host.
  public internal(set) var delivery: Delivery

  /// The latest outcome seen, or `nil` before the first; its state only moves forward.
  public internal(set) var outcome: CommandOutcome?

  /// How many times the request was sent.
  public internal(set) var attempts: Int

  /// Why the last call about this request gave no outcome, or `nil` after one that did.
  public internal(set) var lastError: HostClientError?
}

/// The commands this app sent, kept in memory only.
///
/// The ledger chooses each request's id, encodes the request once and keeps its bytes, so that a
/// retry sends exactly the same request again, signed afresh. Outcomes from any source (a reply,
/// an outcome read, a status item, a snapshot) only ever move a command's state forward. After a
/// reconnect, ``reconcile()`` asks the host about each command by its request id.
public actor CommandLedger {
  /// The most settled commands kept; older settled commands are dropped first.
  public static let finalLimit = 256

  private let service: any CommandService
  private let makeRequestID: @Sendable () -> String
  private var entries: [String: LedgerEntry] = [:]
  private var order: [String] = []
  private var inFlight: Set<String> = []

  /// A ledger sending through `service`, with request ids from `makeRequestID`: by default a
  /// random UUID, version 4, in lowercase.
  public init(
    service: any CommandService,
    makeRequestID: @escaping @Sendable () -> String = { UUID().uuidString.lowercased() }
  ) {
    self.service = service
    self.makeRequestID = makeRequestID
  }

  /// Every command kept, oldest first.
  public var all: [LedgerEntry] { order.compactMap { entries[$0] } }

  /// The command with the request id `requestID`, if kept.
  public func entry(_ requestID: String) -> LedgerEntry? { entries[requestID] }

  /// Records a new command under a fresh request id and sends it once.
  ///
  /// - Returns: The command's entry after the first attempt.
  /// - Throws: An encoding error, before anything is recorded or sent.
  @discardableResult
  public func submit(
    command: CommandName,
    fence: Fence?,
    taskID: String?,
    args: CommandArgs
  ) async throws -> LedgerEntry {
    let requestID = makeRequestID()
    let request = CommandRequest(
      requestID: requestID,
      command: command,
      fence: fence,
      taskID: taskID,
      args: args
    )
    let initial = LedgerEntry(
      requestID: requestID,
      command: command,
      body: try JSONCoding.makeEncoder().encode(request),
      delivery: .unanswered,
      outcome: nil,
      attempts: 0,
      lastError: nil
    )
    entries[requestID] = initial
    order.append(requestID)
    let sent = await send(requestID)
    prune()
    return sent ?? initial
  }

  /// Takes an outcome the host reported; an outcome of a request this ledger does not hold is
  /// ignored.
  ///
  /// - Returns: Whether the command's entry changed.
  @discardableResult
  public func apply(_ outcome: CommandOutcome) -> Bool {
    guard var entry = entries[outcome.requestID], outcome.command == entry.command else {
      return false
    }
    // Across states only a move the host could make is taken. Within one state a differing
    // copy replaces the held one: the host changes a command's record only as it moves its
    // state, so its copies of one state agree.
    var changed: Bool
    if let current = entry.outcome {
      changed =
        current.state == outcome.state ? current != outcome : current.state.precedes(outcome.state)
    } else {
      changed = true
    }
    if changed {
      entry.outcome = outcome
    }
    if entry.delivery != .recorded {
      entry.delivery = .recorded
      changed = true
    }
    if changed {
      entry.lastError = nil
      entries[outcome.requestID] = entry
      prune()
    }
    return changed
  }

  /// Takes every outcome in `outcomes`, such as a snapshot's commands.
  ///
  /// - Returns: The request ids whose entries changed.
  @discardableResult
  public func apply(_ outcomes: [CommandOutcome]) -> [String] {
    outcomes.filter { apply($0) }.map(\.requestID)
  }

  /// Asks the host about every command not yet settled, oldest first: an unanswered request is
  /// sent again, byte for byte, and a recorded one whose state is not final is read by its id.
  public func reconcile() async {
    for requestID in order {
      guard let entry = entries[requestID], !inFlight.contains(requestID) else { continue }
      switch entry.delivery {
      case .unanswered:
        await send(requestID)
      case .recorded where entry.outcome.map({ !$0.state.isFinal }) ?? true:
        await refresh(requestID)
      case .recorded, .refused, .notRecorded:
        continue
      }
    }
    prune()
  }

  /// One attempt to send `requestID`'s bytes, unless one is already in progress.
  ///
  /// - Returns: The entry afterwards.
  @discardableResult
  private func send(_ requestID: String) async -> LedgerEntry? {
    guard let entry = entries[requestID], inFlight.insert(requestID).inserted else {
      return entries[requestID]
    }
    defer { inFlight.remove(requestID) }
    entries[requestID]?.attempts += 1
    do {
      let reply = try await service.submitCommand(entry.body)
      if let mismatch = Self.mismatch(reply, requestID: requestID, command: entry.command) {
        entries[requestID]?.lastError = mismatch
      } else {
        apply(reply.message)
        entries[requestID]?.lastError = nil
      }
    } catch let error as HostClientError {
      entries[requestID]?.lastError = error
      if case .refused(let refusal, _) = error, Self.neverRecorded(refusal),
        entries[requestID]?.delivery == .unanswered
      {
        entries[requestID]?.delivery = .refused(refusal)
      }
    } catch {
      entries[requestID]?.lastError = .unreachable(String(describing: error))
    }
    return entries[requestID]
  }

  /// One read of `requestID`'s outcome, unless a call about it is already in progress.
  private func refresh(_ requestID: String) async {
    guard let entry = entries[requestID], inFlight.insert(requestID).inserted else { return }
    defer { inFlight.remove(requestID) }
    do {
      let reply = try await service.outcome(of: requestID)
      if let mismatch = Self.mismatch(reply, requestID: requestID, command: entry.command) {
        entries[requestID]?.lastError = mismatch
      } else {
        apply(reply.message)
        entries[requestID]?.lastError = nil
      }
    } catch let error as HostClientError {
      entries[requestID]?.lastError = error
      if case .refused(let refusal, _) = error, refusal.code == .known(.requestNotFound) {
        entries[requestID]?.delivery = .notRecorded
      }
    } catch {
      entries[requestID]?.lastError = .unreachable(String(describing: error))
    }
  }

  /// Why `reply` cannot be the outcome of `requestID`, a `command` request; `nil` if it can be.
  static func mismatch(
    _ reply: HostReply<CommandOutcome>,
    requestID: String,
    command: CommandName
  ) -> HostClientError? {
    guard reply.message.requestID == requestID, reply.message.command == command else {
      return .malformed(
        status: reply.status,
        detail: "the outcome is of a \(reply.message.command.rawValue) request "
          + "\(reply.message.requestID), not of the \(command.rawValue) request \(requestID)"
      )
    }
    return nil
  }

  /// Whether `refusal` means that the host did not record the request and never will: a client
  /// error other than `401`. A `401` or a server error leaves the request to be sent again.
  static func neverRecorded(_ refusal: HostRefusal) -> Bool {
    (400..<500).contains(refusal.status) && refusal.status != 401
  }

  /// Drops the oldest settled commands beyond ``finalLimit``: those in a final state, and those
  /// the host refused or no longer records, which no reconciliation asks about again.
  private func prune() {
    let finals = order.filter { requestID in
      guard let entry = entries[requestID] else { return false }
      switch entry.delivery {
      case .refused, .notRecorded:
        return true
      case .recorded:
        return entry.outcome?.state.isFinal ?? false
      case .unanswered:
        return false
      }
    }
    guard finals.count > Self.finalLimit else { return }
    let dropped = Set(finals.prefix(finals.count - Self.finalLimit))
    order.removeAll { dropped.contains($0) }
    for requestID in dropped {
      entries[requestID] = nil
    }
  }
}
