import Foundation

/// The calls a terminal control makes to the host.
public protocol TerminalService: CommandService {
  /// Reads a terminal's output; see ``HostClient/terminalOutput(id:offset:wait:)``.
  func terminalOutput(id terminalID: String, offset: Int, wait: Int) async throws
    -> HostReply<TerminalChunk>
}

extension HostClient: TerminalService {}

/// A terminal's window size.
public struct TerminalSize: Hashable, Sendable, CustomStringConvertible {
  /// The rows.
  public let rows: Int

  /// The columns.
  public let cols: Int

  /// A size of `rows` by `cols`.
  public init(rows: Int, cols: Int) {
    self.rows = rows
    self.cols = cols
  }

  /// The size as columns by rows, such as `80x24`.
  public var description: String { "\(cols)x\(rows)" }
}

/// Why a terminal control refused input or a size without sending it.
public enum TerminalRefusal: Hashable, Sendable, CustomStringConvertible {
  /// The host does not offer the command for the terminal now: its writer is not you, or its
  /// process does not run.
  case notOffered

  /// The Claude terminal's fence cannot be built now.
  case unfenced(TerminalFence.Unavailable)

  /// One call of input larger than one request carries.
  case tooLarge(bytes: Int)

  /// As much input as may wait to be sent is waiting already.
  case queueFull

  public var description: String {
    switch self {
    case .notOffered:
      return "the host does not offer this command for the terminal now"
    case .unfenced(.noProcess):
      return "the terminal has no process"
    case .unfenced(.noSession):
      return "the terminal names no session"
    case .unfenced(.noSelection):
      return "no session is selected"
    case .unfenced(.offSelection):
      return "the terminal speaks for another session than the selected one"
    case .tooLarge(let bytes):
      return "\(bytes) bytes are more than one request carries (\(TerminalControl.largestRequest))"
    case .queueFull:
      return "\(TerminalControl.largestQueue) bytes of input are waiting to be sent already"
    }
  }
}

/// What became of input handed to a terminal control.
public enum InputAcceptance: Hashable, Sendable {
  /// Queued, to be sent in order.
  case queued

  /// Refused, and not queued.
  case refused(TerminalRefusal)
}

/// Why a terminal control stopped reading the terminal's output.
public enum TerminalReadStop: Hashable, Sendable {
  /// The output ended: nothing follows the last byte read.
  case ended

  /// The host shows the terminal no more (`404`).
  case notShown(HostRefusal)

  /// The host refused the read in a way no retry changes (`400`).
  case refused(HostRefusal)

  /// The offset read from expired, and no screen snapshot stands for the bytes missed (`410`).
  /// Reading goes on once the terminal's published earliest offset passes `offset`.
  case expired(HostRefusal, offset: Int)

  /// The read could not be built, for the reason given.
  case unsendable(String)
}

/// What a terminal control reports to its pane.
public enum TerminalEvent: Hashable, Sendable {
  /// Start the view again, empty: what follows draws it.
  case reset

  /// A screen snapshot to draw, standing for the output before its offset.
  case screen(ScreenState)

  /// The terminal's next bytes, from `offset`.
  case output(Data, offset: Int)

  /// The output from `from` to `to` was not read and never will be; reading goes on from `to`.
  case missed(from: Int, to: Int)

  /// A read failed; it is made again after the retry delay.
  case readFailure(HostClientError)

  /// Reading stopped, for the reason given.
  case stopped(TerminalReadStop)

  /// The counts changed.
  case report(TerminalReport)
}

/// A terminal control's counts, for its pane: input bytes by what became of them, the output's
/// gaps and missed bytes, the window size, and the request in flight.
public struct TerminalReport: Hashable, Sendable {
  /// Input bytes typed and queued.
  public internal(set) var typedBytes = 0

  /// Input bytes waiting to be sent.
  public internal(set) var waitingBytes = 0

  /// Input bytes never sent: refused when typed, or dropped unsent once 10 s old or when the
  /// terminal stopped offering input.
  public internal(set) var droppedBytes = 0

  /// Input bytes sent in requests.
  public internal(set) var sentBytes = 0

  /// Input bytes the terminal took.
  public internal(set) var appliedBytes = 0

  /// Input bytes refused by the host or the terminal's owner, or discarded undelivered.
  public internal(set) var refusedBytes = 0

  /// Input bytes sent whose fate is not known.
  public internal(set) var unknownBytes = 0

  /// The gaps read: output the host replaced with a screen snapshot.
  public internal(set) var gaps = 0

  /// Output bytes never read, after an expired offset.
  public internal(set) var missedBytes = 0

  /// The size last applied for this control, or the terminal's own before any.
  public internal(set) var appliedSize: TerminalSize

  /// The size asked for, while it differs from the applied one.
  public internal(set) var wantedSize: TerminalSize?

  /// Whether the size asked for is held: it was not applied, or could not be sent, so it is sent
  /// again only at the terminal's next update or the next resize.
  public internal(set) var sizeHeld = false

  /// The command of the request sent and not yet settled, if any; there is one at a time.
  public internal(set) var inFlight: CommandName?

  /// The last thing that did not go as asked, and why.
  public internal(set) var lastProblem: String?

  init(appliedSize: TerminalSize) {
    self.appliedSize = appliedSize
  }
}

/// One terminal's pane, as the app drives it (plan R3 6.1 and 6.6): the terminal's output read in
/// order, and your input and window size sent as commands.
///
/// **Output.** Read by offset from the terminal's first byte, each read waiting up to 25 s. A gap
/// (the offset read from has expired) resets the view, draws the screen snapshot that stands for
/// the expired bytes, then the bytes after it. Reading stops when the output ends, when the host no
/// longer shows the terminal (`404`), and when it refuses the read for good (`400`). An offset that
/// expired with no snapshot to stand for it (`410`) stops reading until the terminal's published
/// earliest offset passes it; reading then goes on from there after a reset, the bytes between
/// reported missed. Any other failure is read again after the retry delay.
///
/// **Input.** Each call of ``type(_:)``, a keystroke or a paste, is checked when it is made: the
/// terminal must offer `terminal.input`, and a Claude terminal's fence must be buildable
/// (``TerminalFence``); the call keeps that fence, so keys typed for one writer never reach the
/// next. Calls are sent in order and whole, in `terminal.input` requests of at most 256 KiB that
/// join consecutive calls with the same fence, one request in flight at a time. A call is never
/// sent once 10 s old: it is dropped and counted, so that keystrokes are never typed late, the
/// rule the host keeps from the moment it records a request (plan R3 6.10). A request is sent
/// again, the same bytes under the same id, only while its oldest call is younger than that; after
/// that it is only asked about by its id.
///
/// **Resize.** ``resize(rows:cols:)`` asks for a window size, clamped to the bound the terminal
/// takes: 1 to 1,000 rows and columns, at most 250,000 cells. The latest size asked for is sent,
/// one request at a time, while it differs from the size last applied and the terminal offers
/// `terminal.resize`. A size not applied is sent again at the terminal's next update, or the next
/// resize; a size another client set later is left alone.
///
/// A request is kept only until its outcome settles it, its bytes then dropped; its counts stay in
/// ``report``.
public actor TerminalControl {
  /// How long each output read waits for a byte, in seconds.
  public static let readWait = HostClient.longestWait

  /// The delay before a failed read is made again, unless configured otherwise.
  public static let defaultRetryDelay: Duration = .seconds(2)

  /// How long typed input may still be sent (plan R3 6.10).
  public static let inputWindow: Duration = .seconds(10)

  /// The most input one request carries, the host's bound, and so the largest call taken.
  public static let largestRequest = 256 * 1024

  /// The most input waiting to be sent.
  public static let largestQueue = 4 * largestRequest

  /// The most rows, and the most columns, of a window.
  public static let largestSide = 1_000

  /// The most cells of a window.
  public static let largestWindow = 250_000

  /// The first wait before a request is sent or asked about again; each wait doubles, up to
  /// ``longestPoll``.
  static let firstPoll: Duration = .milliseconds(25)

  /// The longest wait before a request is sent or asked about again.
  static let longestPoll: Duration = .milliseconds(400)

  /// The terminal this control drives.
  public nonisolated let terminalID: String

  private let service: any TerminalService
  private let retryDelay: Duration
  private let now: @Sendable () -> ContinuousClock.Instant
  private let sleep: @Sendable (Duration) async throws -> Void
  private let makeRequestID: @Sendable () -> String

  private var terminal: TerminalState
  private var selection: SelectionView?
  private var queue: [TypedInput] = []
  private var wanted: TerminalSize?
  private var applied: TerminalSize
  private var counts: TerminalReport
  private var running = false
  private var waiters: [Waiter: CheckedContinuation<Void, Never>] = [:]
  private var woken: Set<Waiter> = []

  /// A control of `terminal`, shown with `selection`, calling `service`: a failed read made again
  /// after `retryDelay`, input aged by `now`, waiting with `sleep`, and request ids from
  /// `makeRequestID`, by default random version 4 UUIDs in lowercase.
  public init(
    terminal: TerminalState,
    selection: SelectionView?,
    service: any TerminalService,
    retryDelay: Duration = TerminalControl.defaultRetryDelay,
    now: @escaping @Sendable () -> ContinuousClock.Instant = { ContinuousClock.now },
    sleep: @escaping @Sendable (Duration) async throws -> Void = { try await Task.sleep(for: $0) },
    makeRequestID: @escaping @Sendable () -> String = { UUID().uuidString.lowercased() }
  ) {
    terminalID = terminal.terminalID
    self.terminal = terminal
    self.selection = selection
    self.service = service
    self.retryDelay = retryDelay
    self.now = now
    self.sleep = sleep
    self.makeRequestID = makeRequestID
    applied = TerminalSize(rows: terminal.rows, cols: terminal.cols)
    counts = TerminalReport(appliedSize: applied)
  }

  /// The counts so far.
  public var report: TerminalReport { counts }

  /// Takes the terminal's latest state and the selection shown with it; a state of another
  /// terminal is ignored. A size not applied is then sent again, and a read stopped at an
  /// expired offset goes on if the published earliest offset passed it.
  public func update(terminal: TerminalState, selection: SelectionView?) {
    guard terminal.terminalID == terminalID else { return }
    self.terminal = terminal
    self.selection = selection
    counts.sizeHeld = false
    wake(.input)
    wake(.output)
  }

  /// Queues `data`, typed now, to be sent whole in one request; returns whether it was queued, or
  /// why not. Empty data is taken and sends nothing.
  public func type(_ data: Data) -> InputAcceptance {
    guard !data.isEmpty else { return .queued }
    dropAged()
    let fence: Fence?
    switch admission(for: .terminalInput) {
    case .admitted(let built):
      fence = built
    case .refused(let refusal):
      return refuse(data, refusal)
    }
    guard data.count <= Self.largestRequest else {
      return refuse(data, .tooLarge(bytes: data.count))
    }
    guard counts.waitingBytes + data.count <= Self.largestQueue else {
      return refuse(data, .queueFull)
    }
    queue.append(TypedInput(data: data, fence: fence, at: now()))
    counts.typedBytes += data.count
    counts.waitingBytes += data.count
    wake(.input)
    return .queued
  }

  /// Asks for the terminal's window to be `rows` by `cols`, clamped to the bound; returns the
  /// size asked for.
  @discardableResult
  public func resize(rows: Int, cols: Int) -> TerminalSize {
    let size = Self.clamped(rows: rows, cols: cols)
    wanted = size
    counts.sizeHeld = false
    counts.wantedSize = size == applied ? nil : size
    wake(.input)
    return size
  }

  /// Reads the terminal's output from its first byte, and sends the input and sizes asked for,
  /// until the calling task is cancelled, handing each event to `deliver`. A second call while one
  /// runs returns at once.
  ///
  /// The output's events come in order, starting with a reset; reports may come between them.
  public func run(_ deliver: @escaping @Sendable (TerminalEvent) async -> Void) async {
    guard !running else { return }
    running = true
    defer { running = false }
    await withTaskGroup(of: Void.self) { group in
      group.addTask { await self.readOutput(deliver) }
      group.addTask { await self.sendRequests(deliver) }
    }
  }

  /// `rows` by `cols` within the window bound: each side 1 to 1,000, and the rows cut so that the
  /// cells are at most 250,000, the columns kept.
  public static func clamped(rows: Int, cols: Int) -> TerminalSize {
    let cols = min(max(cols, 1), largestSide)
    let rows = min(max(rows, 1), largestSide, largestWindow / cols)
    return TerminalSize(rows: rows, cols: cols)
  }

  // MARK: Output

  /// Reads the output from offset 0 until it ends, the host stops it, or the task is cancelled.
  private func readOutput(_ deliver: @Sendable (TerminalEvent) async -> Void) async {
    var offset = 0
    await deliver(.reset)
    while !Task.isCancelled {
      let reply: HostReply<TerminalChunk>
      do {
        reply = try await service.terminalOutput(
          id: terminalID, offset: offset, wait: Self.readWait)
      } catch {
        guard !(error is CancellationError), !Task.isCancelled else { return }
        let failure = Self.clientError(error)
        switch failure {
        case .refused(let refusal, _) where refusal.status == 404:
          await deliver(.stopped(.notShown(refusal)))
          return
        case .refused(let refusal, _) where refusal.status == 400:
          await deliver(.stopped(.refused(refusal)))
          return
        case .refused(let refusal, _) where refusal.status == 410:
          await deliver(.stopped(.expired(refusal, offset: offset)))
          guard let resumed = await earliestPassing(offset) else { return }
          counts.missedBytes += resumed - offset
          await deliver(.reset)
          await deliver(.missed(from: offset, to: resumed))
          await deliver(.report(counts))
          offset = resumed
        case .unsendable(let reason):
          await deliver(.stopped(.unsendable(reason)))
          return
        default:
          await deliver(.readFailure(failure))
          guard (try? await sleep(retryDelay)) != nil else { return }
        }
        continue
      }
      let chunk = reply.message
      if let problem = Self.problem(with: chunk, terminalID: terminalID, readFrom: offset) {
        await deliver(.readFailure(.malformed(status: reply.status, detail: problem)))
        guard (try? await sleep(retryDelay)) != nil else { return }
        continue
      }
      if let screen = chunk.screen {
        counts.gaps += 1
        await deliver(.reset)
        await deliver(.screen(screen))
        await deliver(.report(counts))
      }
      if !chunk.data.isEmpty {
        await deliver(.output(chunk.data, offset: chunk.offset))
      }
      offset = chunk.nextOffset
      if chunk.ended {
        await deliver(.stopped(.ended))
        return
      }
    }
  }

  /// The terminal's published earliest offset once it passes `offset`; `nil` once the task is
  /// cancelled.
  private func earliestPassing(_ offset: Int) async -> Int? {
    while !Task.isCancelled {
      if terminal.earliestOffset > offset {
        return terminal.earliestOffset
      }
      await wait(for: .output)
    }
    return nil
  }

  /// Why `chunk` cannot be the answer to a read of terminal `terminalID` from `offset`; `nil` if it
  /// can be. It must be the terminal's, start at the offset (after it, with a gap), carry a screen
  /// exactly with a gap, that screen the terminal's and at the chunk's start, and end at its last
  /// byte.
  static func problem(with chunk: TerminalChunk, terminalID: String, readFrom offset: Int)
    -> String?
  {
    guard chunk.terminalID == terminalID else {
      return "the chunk is terminal \(chunk.terminalID)'s, not \(terminalID)'s"
    }
    if chunk.gap {
      guard let screen = chunk.screen else {
        return "a gap without a screen"
      }
      guard chunk.offset > offset else {
        return "a gap at \(chunk.offset), not after \(offset)"
      }
      guard screen.terminalID == terminalID, screen.offset == chunk.offset else {
        return "a screen of terminal \(screen.terminalID) at \(screen.offset), not this chunk's"
      }
    } else {
      guard chunk.screen == nil else {
        return "a screen without a gap"
      }
      guard chunk.offset == offset else {
        return "a chunk at \(chunk.offset), read from \(offset)"
      }
    }
    let (end, overflow) = chunk.offset.addingReportingOverflow(chunk.data.count)
    guard !overflow, end == chunk.nextOffset else {
      return "next_offset \(chunk.nextOffset) does not follow \(chunk.data.count) bytes from "
        + "\(chunk.offset)"
    }
    return nil
  }

  // MARK: Input and resize

  /// Sends the queued input and the size asked for, one request at a time, until the task is
  /// cancelled.
  private func sendRequests(_ deliver: @Sendable (TerminalEvent) async -> Void) async {
    while !Task.isCancelled {
      if dropUnsendable() {
        await deliver(.report(counts))
      }
      switch nextRequest() {
      case .request(let request):
        await settle(request)
        await deliver(.report(counts))
      case .skipped:
        await deliver(.report(counts))
      case .none:
        await wait(for: .input)
      }
    }
  }

  /// Drops the queued input that can no longer be sent: calls 10 s old, and every call while the
  /// terminal does not offer input. Whether anything was dropped.
  private func dropUnsendable() -> Bool {
    let aged = dropAged()
    guard !queue.isEmpty, !terminal.offers.commands.contains(.terminalInput) else { return aged }
    drop(queue.count, problem: "input dropped: \(TerminalRefusal.notOffered)")
    return true
  }

  /// Drops the queued calls 10 s old; whether there were any.
  @discardableResult
  private func dropAged() -> Bool {
    let moment = now()
    let count = queue.prefix(while: { $0.at.duration(to: moment) >= Self.inputWindow }).count
    guard count > 0 else { return false }
    drop(count, problem: "input dropped: not sent within 10 s")
    return true
  }

  /// Drops the first `count` queued calls, counting their bytes.
  private func drop(_ count: Int, problem: String) {
    let bytes = queue.prefix(count).reduce(0) { $0 + $1.data.count }
    queue.removeFirst(count)
    counts.waitingBytes -= bytes
    counts.droppedBytes += bytes
    counts.lastProblem = problem
  }

  /// The next request to send: queued input first, then the size asked for.
  private func nextRequest() -> Next {
    if let first = queue.first {
      var count = 1
      var bytes = first.data.count
      for call in queue.dropFirst() {
        guard call.fence == first.fence, bytes + call.data.count <= Self.largestRequest else {
          break
        }
        count += 1
        bytes += call.data.count
      }
      var data = Data(capacity: bytes)
      for call in queue.prefix(count) {
        data.append(call.data)
      }
      queue.removeFirst(count)
      counts.waitingBytes -= bytes
      let args = TerminalInputArgs(terminalID: terminalID, data: data, pendingVersion: nil)
      return build(
        .terminalInput, fence: first.fence, args: .terminalInput(args), inputBytes: bytes,
        size: nil, oldest: first.at)
    }
    guard let size = wanted, size != applied, !counts.sizeHeld,
      case .admitted(let fence) = admission(for: .terminalResize)
    else {
      return .none
    }
    let args = TerminalResizeArgs(terminalID: terminalID, rows: size.rows, cols: size.cols)
    return build(
      .terminalResize, fence: fence, args: .terminalResize(args), inputBytes: 0, size: size,
      oldest: now())
  }

  /// A request of `command` under a new id, its bytes encoded once.
  private func build(
    _ command: CommandName, fence: Fence?, args: CommandArgs, inputBytes: Int,
    size: TerminalSize?, oldest: ContinuousClock.Instant
  ) -> Next {
    let requestID = makeRequestID()
    let request = CommandRequest(
      requestID: requestID, command: command, fence: fence, taskID: nil, args: args)
    do {
      let body = try JSONCoding.makeEncoder().encode(request)
      return .request(
        OutgoingRequest(
          requestID: requestID, command: command, body: body, inputBytes: inputBytes, size: size,
          oldest: oldest))
    } catch {
      counts.droppedBytes += inputBytes
      counts.lastProblem = "\(command.rawValue) was not sent: it could not be encoded (\(error))"
      if size != nil {
        counts.sizeHeld = true
      }
      return .skipped
    }
  }

  /// Sends `request`, then follows it until its outcome settles it, and counts it.
  private func settle(_ request: OutgoingRequest) async {
    counts.sentBytes += request.inputBytes
    counts.inFlight = request.command
    var outcome: CommandOutcome?
    var poll = Self.firstPoll
    var first = true
    while true {
      if let current = outcome, Self.settles(current.state) {
        count(request, .outcome(current))
        return
      }
      if !first {
        guard (try? await sleep(poll)) != nil, !Task.isCancelled else {
          count(request, .cancelled)
          return
        }
        poll = min(poll * 2, Self.longestPoll)
      }
      first = false
      let answer: Answer
      if outcome == nil && request.oldest.duration(to: now()) < Self.inputWindow {
        answer = await submit(request)
      } else {
        answer = await ask(request)
      }
      switch answer {
      case .outcome(let next):
        outcome = Self.later(outcome, next)
      case .refused(let refusal):
        count(request, .refused(refusal))
        return
      case .notRecorded:
        count(request, .notRecorded)
        return
      case .failed:
        continue
      }
    }
  }

  /// One send of `request`'s exact bytes.
  private func submit(_ request: OutgoingRequest) async -> Answer {
    do {
      let reply = try await service.submitCommand(request.body)
      if let mismatch = CommandLedger.mismatch(
        reply, requestID: request.requestID, command: request.command)
      {
        return .failed(mismatch)
      }
      return .outcome(reply.message)
    } catch {
      let failure = Self.clientError(error)
      if case .refused(let refusal, _) = failure, CommandLedger.neverRecorded(refusal) {
        return .refused(refusal)
      }
      return .failed(failure)
    }
  }

  /// One read of `request`'s outcome by its id.
  private func ask(_ request: OutgoingRequest) async -> Answer {
    do {
      let reply = try await service.outcome(of: request.requestID)
      if let mismatch = CommandLedger.mismatch(
        reply, requestID: request.requestID, command: request.command)
      {
        return .failed(mismatch)
      }
      return .outcome(reply.message)
    } catch {
      let failure = Self.clientError(error)
      if case .refused(let refusal, _) = failure, refusal.code == .known(.requestNotFound) {
        return .notRecorded
      }
      return .failed(failure)
    }
  }

  /// Counts what became of `request`.
  private func count(_ request: OutgoingRequest, _ end: RequestEnd) {
    counts.inFlight = nil
    let bytes = request.inputBytes
    var appliedNow = false
    switch end {
    case .outcome(let outcome):
      switch outcome.state {
      case .applied:
        appliedNow = true
        if let delivery = outcome.delivery {
          counts.appliedBytes += delivery.deliveredBytes
          counts.refusedBytes += delivery.discardedBytes
          if delivery.discardedBytes > 0 {
            counts.lastProblem =
              "\(outcome.command.rawValue) applied \(delivery.deliveredBytes) of "
              + "\(delivery.totalBytes) bytes; the terminal discarded the rest"
          }
        } else {
          counts.appliedBytes += bytes
        }
      case .denied, .notApplied:
        counts.refusedBytes += outcome.refusedBytes ?? bytes
        counts.lastProblem = Self.describe(outcome)
      case .queued, .committed, .applicationUnknown:
        counts.unknownBytes += bytes
        counts.lastProblem = Self.describe(outcome)
      }
    case .refused(let refusal):
      counts.refusedBytes += bytes
      counts.lastProblem =
        "\(request.command.rawValue) refused (\(refusal.code.rawValue)): \(refusal.message)"
    case .notRecorded:
      counts.unknownBytes += bytes
      counts.lastProblem =
        "\(request.command.rawValue) \(request.requestID): the host no longer records it"
    case .cancelled:
      counts.unknownBytes += bytes
    }
    guard let size = request.size else { return }
    if appliedNow {
      applied = size
      counts.appliedSize = size
    } else if case .cancelled = end {
      // Stopping: the size stays asked for, for a later run.
    } else {
      counts.sizeHeld = true
    }
    counts.wantedSize = wanted.flatMap { $0 == applied ? nil : $0 }
  }

  /// Whether `command` may be sent now, and with which fence: the terminal must offer it, and a
  /// Claude terminal's fence must be buildable.
  private func admission(for command: CommandName) -> Admission {
    guard terminal.offers.commands.contains(command) else {
      return .refused(.notOffered)
    }
    switch TerminalFence(terminal: terminal, selection: selection) {
    case .unfenced:
      return .admitted(nil)
    case .fence(let fence):
      return .admitted(fence)
    case .unavailable(let reason):
      return .refused(.unfenced(reason))
    }
  }

  /// Refuses `data`, counting it.
  private func refuse(_ data: Data, _ refusal: TerminalRefusal) -> InputAcceptance {
    counts.droppedBytes += data.count
    counts.lastProblem = "input refused: \(refusal)"
    return .refused(refusal)
  }

  /// Whether a request in `state` frees the control for the next one: a final state, or
  /// `application_unknown`, since waiting longer would only age the input behind it.
  static func settles(_ state: CommandState) -> Bool {
    state.isFinal || state == .applicationUnknown
  }

  /// The later of two copies of a request's outcome: a copy replaces the one held only in the same
  /// state or in a state the held one can move to, as the command ledger takes them.
  static func later(_ held: CommandOutcome?, _ next: CommandOutcome) -> CommandOutcome {
    guard let held else { return next }
    return held.state == next.state || held.state.precedes(next.state) ? next : held
  }

  /// An outcome as one line: its command, its state and its reason.
  static func describe(_ outcome: CommandOutcome) -> String {
    "\(outcome.command.rawValue) \(outcome.state.rawValue)"
      + (outcome.reason.map { ": \($0)" } ?? "")
  }

  /// `error` as a client error; one from elsewhere means the host could not be reached.
  static func clientError(_ error: any Error) -> HostClientError {
    (error as? HostClientError) ?? .unreachable(String(describing: error))
  }

  // MARK: Waiting

  /// Waits until `wake(waiter)` or the task's cancellation; returns at once if woken since the
  /// last wait. A waiter checks its condition again after every return.
  private func wait(for waiter: Waiter) async {
    if woken.remove(waiter) != nil {
      return
    }
    await withTaskCancellationHandler {
      await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
        if Task.isCancelled || woken.remove(waiter) != nil {
          continuation.resume()
        } else {
          waiters.updateValue(continuation, forKey: waiter)?.resume()
        }
      }
    } onCancel: {
      Task { await self.wake(waiter) }
    }
  }

  /// Wakes `waiter`, or has its next wait return at once.
  private func wake(_ waiter: Waiter) {
    if let continuation = waiters.removeValue(forKey: waiter) {
      continuation.resume()
    } else {
      woken.insert(waiter)
    }
  }

  // MARK: Types

  /// One call of ``type(_:)``: its bytes, the fence it was typed under, and when.
  private struct TypedInput {
    let data: Data
    let fence: Fence?
    let at: ContinuousClock.Instant
  }

  /// A request sent or to be sent: its id, command and exact bytes; for input, its size in input
  /// bytes and its oldest call's time; for a resize, the size.
  private struct OutgoingRequest {
    let requestID: String
    let command: CommandName
    let body: Data
    let inputBytes: Int
    let size: TerminalSize?
    let oldest: ContinuousClock.Instant
  }

  /// What the input loop does next.
  private enum Next {
    case request(OutgoingRequest)
    case skipped
    case none
  }

  /// One call's answer about a request.
  private enum Answer {
    case outcome(CommandOutcome)
    case refused(HostRefusal)
    case notRecorded
    case failed(HostClientError)
  }

  /// What became of a request.
  private enum RequestEnd {
    case outcome(CommandOutcome)
    case refused(HostRefusal)
    case notRecorded
    case cancelled
  }

  /// Whether a command may be sent now, with its fence (`nil` for the Codex terminal).
  private enum Admission {
    case admitted(Fence?)
    case refused(TerminalRefusal)
  }

  /// The loops that wait.
  private enum Waiter: Hashable {
    case input
    case output
  }
}

/// Tells your keystrokes from a terminal view's own replies.
///
/// A terminal view answers some of the output it is fed, a cursor position report or a device
/// attributes query, at once, inside its feed call, through the same callback as typed keys. The
/// terminal's owner answers those queries itself, so the view's replies must never reach the
/// terminal as input. Feed the view inside ``feeding(_:)``, and pass everything the view sends
/// through ``typed(_:)``: what arrives while feeding is a reply, dropped and counted; anything else
/// was typed. Keystrokes cannot arrive during a feed when both run on one thread.
///
/// For one thread: not `Sendable`.
public final class TerminalReplyFilter {
  /// The bytes of the view's replies dropped so far.
  public private(set) var droppedBytes = 0

  private var depth = 0

  /// A filter with nothing dropped yet.
  public init() {}

  /// Runs `feed`, which feeds the view, dropping whatever the view sends meanwhile.
  public func feeding<Result>(_ feed: () throws -> Result) rethrows -> Result {
    depth += 1
    defer { depth -= 1 }
    return try feed()
  }

  /// `data` if it was typed; `nil` if the view sent it while being fed, as its own reply.
  public func typed(_ data: Data) -> Data? {
    guard depth == 0 else {
      droppedBytes += data.count
      return nil
    }
    return data
  }
}

@available(*, unavailable)
extension TerminalReplyFilter: Sendable {}
