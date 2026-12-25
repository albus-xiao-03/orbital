import Foundation
import Observation
import OrbitalMonitorCore

/// The calls the app makes to the host: its hello, the channel follower's two, and the terminal
/// controls' three.
protocol MonitorService: ChannelService, TerminalService {
  /// The host's hello: its versions, capabilities, machine and sandboxes.
  func hello() async throws -> HostReply<Hello>
}

extension HostClient: MonitorService {}

/// Where the app stands with the host.
enum ConnectionState: Equatable, Sendable {
  /// Not following the host.
  case notStarted

  /// No monitor key could be read yet, for the reason given; the file is read again after the
  /// retry delay.
  case noKey(problem: String)

  /// The host address cannot be used, for the reason given; nothing is sent.
  case unusableAddress(problem: String)

  /// A key is in use, and no verified answer has arrived yet.
  case connecting

  /// The host's answers verify: the host instance `instance` has answered since `since`.
  case connected(instance: String, since: Date)

  /// Calls have failed since `since`, the latest with `problem`; the follower tries again.
  case failing(problem: HostClientError, since: Date)
}

/// The host's state as the app last learned it: a snapshot, then each status item since, applied
/// in order.
///
/// A status item carries a whole object, or null once the object is gone, so applying one
/// replaces or removes what it names. An item of a kind this build does not know is skipped.
/// Command outcomes are not kept here: each concerns the ledger of the app that sent the command.
struct HostState: Equatable, Sendable {
  /// When the host took the snapshot.
  var asOf: Date

  /// Each part's state, by name: available, or unavailable with the host's reason.
  var parts: [String: PartStatus]

  /// The selection record: the engagement, the selected session, holds and links.
  var selection: SelectionView?

  /// The open engagement's tasks, in the snapshot's order, new ones after them.
  var bindings: [TaskBindingView]

  /// The terminals the host publishes.
  var terminals: [TerminalState]

  /// Thread C's state.
  var codex: CodexState?

  /// Each provider's usage.
  var usage: [UsageView]

  /// Each agent's Git summary.
  var git: GitSummaries?

  /// The host's latest resource sample.
  var metrics: MetricsSample?

  /// The health of each component the host measures.
  var health: [HealthItem]

  /// The versions the host knows.
  var versions: Versions?

  /// The state `snapshot` gives.
  init(_ snapshot: Snapshot) {
    asOf = snapshot.asOf
    parts = snapshot.parts
    selection = snapshot.selection
    bindings = snapshot.bindings ?? []
    terminals = snapshot.terminals ?? []
    codex = snapshot.codex
    usage = snapshot.usage ?? []
    git = snapshot.git
    metrics = snapshot.metrics
    health = snapshot.health ?? []
    versions = snapshot.versions
  }

  /// Applies one status item.
  mutating func apply(_ item: StatusItem) {
    switch item.value {
    case .selection(let value)?:
      selection = value
    case .binding(let value)?:
      Self.put(value, in: &bindings, id: \.taskID)
    case .terminal(let value)?:
      Self.put(value, in: &terminals, id: \.terminalID)
    case .health(let value)?:
      Self.put(value, in: &health, id: \.component.rawValue)
    case .metrics(let value)?:
      metrics = value
    case .usage(let value)?:
      Self.put(value, in: &usage, id: \.provider.rawValue)
    case .versions(let value)?:
      versions = value
    case .command?, .unknown?:
      break
    case nil:
      remove(item)
    }
  }

  /// Removes what an item without a value names.
  private mutating func remove(_ item: StatusItem) {
    guard case .known(let kind) = item.kind else { return }
    switch kind {
    case .selection:
      selection = nil
    case .binding:
      Self.drop(item.id, from: &bindings, id: \.taskID)
    case .terminal:
      Self.drop(item.id, from: &terminals, id: \.terminalID)
    case .health:
      Self.drop(item.id, from: &health, id: \.component.rawValue)
    case .metrics:
      metrics = nil
    case .usage:
      Self.drop(item.id, from: &usage, id: \.provider.rawValue)
    case .versions:
      versions = nil
    case .command:
      break
    }
  }

  /// Replaces the element with `value`'s id by `value`, or appends `value`.
  private static func put<Element>(
    _ value: Element,
    in list: inout [Element],
    id: KeyPath<Element, String>
  ) {
    if let index = list.firstIndex(where: { $0[keyPath: id] == value[keyPath: id] }) {
      list[index] = value
    } else {
      list.append(value)
    }
  }

  /// Removes the element whose id is `itemID`.
  private static func drop<Element>(
    _ itemID: String?,
    from list: inout [Element],
    id: KeyPath<Element, String>
  ) {
    guard let itemID else { return }
    list.removeAll { $0[keyPath: id] == itemID }
  }
}

/// A label and its value, as the panels list them.
struct LabeledValue: Identifiable, Equatable, Sendable {
  /// The row's identity in a list; its label unless given.
  let id: String

  /// What the value is.
  let label: String

  /// The value as shown, ids cut short.
  let value: String

  /// The value in full, for its tooltip.
  let detail: String

  /// A row showing `value` under `label`, with `detail` as its tooltip, `value` itself unless
  /// given.
  init(_ label: String, _ value: String, detail: String? = nil, id: String? = nil) {
    self.id = id ?? label
    self.label = label
    self.value = value
    self.detail = detail ?? value
  }
}

/// A row of the reports view: one of R2's task events, or a mark where events may be missing.
enum ReportEntry: Identifiable, Equatable, Sendable {
  /// An event as the events channel brought it; the model's `number`th row.
  case event(TaskEventItem, number: Int)

  /// Events between the rows on either side may be missing, for the reason given; the model's
  /// `number`th row.
  case missing(reason: String, number: Int)

  /// The row's number: how many rows the model had added before it, so unique in the list.
  var id: Int {
    switch self {
    case .event(_, let number), .missing(_, let number):
      return number
    }
  }
}

/// A row of the reports view as shown.
struct ReportLine: Identifiable, Equatable, Sendable {
  /// The row's number in the model's list.
  let id: Int

  /// When the event happened, in your zone with UTC beside it; empty for a mark.
  let time: String

  /// What the event reports and who published it; for a mark, its sentence.
  let kind: String

  /// The event's task, cut short; empty for a mark.
  let task: String

  /// The event's payload as compact JSON, cut short; for a mark, its reason.
  let detail: String

  /// The event's ids and payload in full, for the row's tooltip; for a mark, its reason.
  let full: String

  /// Whether the row marks events that may be missing.
  let isMark: Bool
}

/// Where a pane's reading stands.
enum PaneReading: Equatable, Sendable {
  /// The pane is not open: nothing is read.
  case closed

  /// The pane is open, and the host shows no terminal for its agent.
  case noTerminal

  /// The terminal's output is read.
  case reading

  /// A read failed, for the reason given; it is made again after the retry delay.
  case retrying(HostClientError)

  /// Reading stopped, for the reason given. After any stop but the output's end and an expired
  /// offset, the terminal is read again from its first byte at its next update.
  case stopped(TerminalReadStop)
}

/// One agent's terminal pane (plan R3 6.1): the terminal the host shows for the agent, its output
/// read while the pane is open, and your keys and window size sent to it.
///
/// The pane shows the agent's current terminal: the selected one, else one whose process has not
/// ended, else the last one the host lists. While the pane is open (``run(_:)``), a terminal
/// control reads that terminal's output from its first byte and hands it to the view, and your
/// keys, the window size and the terminal's updates reach the control in the order they came.
/// Another terminal shown starts another control, from a reset. Closing the pane only stops
/// reading: nothing changes on the host.
///
/// Your keys reach the control only while the pane has the focus, and the control sends them only
/// while the host offers the terminal input: a Claude terminal takes none while its writer is not
/// you, and the pane says who holds it (``readOnlyText``).
@MainActor
@Observable
final class TerminalPane {
  /// The agent whose terminal the pane shows.
  let agent: Agent

  /// The terminal shown, as the host last published it; `nil` while it shows none for the agent.
  private(set) var terminal: TerminalState?

  /// The selection shown with the terminal.
  private(set) var selection: SelectionView?

  /// Where the reading stands.
  private(set) var reading = PaneReading.closed

  /// The counts of the control reading now, or of the last one.
  private(set) var report: TerminalReport?

  /// Whether the pane has the focus: only then do your keys reach its terminal. The model moves
  /// the focus (``AppModel/focus(_:)``).
  var isFocused = false

  /// The window size the view last asked for, clamped; each control started gets it.
  private(set) var viewSize: TerminalSize?

  /// Bytes typed while the pane could not take them: without the focus, or while not open.
  private(set) var unsentBytes = 0

  private let service: any TerminalService
  private let times: TimeFormatting
  private let retryDelay: Duration
  private let sleep: @Sendable (Duration) async throws -> Void
  @ObservationIgnored private var inputs: AsyncStream<PaneInput>.Continuation?
  @ObservationIgnored private var readingNumber = 0

  /// A pane for `agent`'s terminal, read through `service`: a failed read made again after
  /// `retryDelay`, waiting with `sleep`, and times shown by `times`.
  init(
    agent: Agent,
    service: any TerminalService,
    times: TimeFormatting,
    retryDelay: Duration,
    sleep: @escaping @Sendable (Duration) async throws -> Void
  ) {
    self.agent = agent
    self.service = service
    self.times = times
    self.retryDelay = retryDelay
    self.sleep = sleep
  }

  /// Takes the terminal the host shows for the agent now, and the selection shown with it.
  func show(_ terminal: TerminalState?, selection: SelectionView?) {
    guard terminal != self.terminal || selection != self.selection else { return }
    self.terminal = terminal
    self.selection = selection
    inputs?.yield(.shown)
  }

  /// Sends `data`, typed in the pane's view, after everything typed before it. Nothing is sent
  /// unless the pane has the focus and is open; such bytes are only counted.
  func type(_ data: Data) {
    guard !data.isEmpty else { return }
    guard isFocused, let inputs else {
      unsentBytes += data.count
      return
    }
    inputs.yield(.keys(data))
  }

  /// Asks for the terminal's window to be `rows` by `cols`, the view's size, clamped to the bound
  /// the terminal takes; each terminal shown later gets it too.
  func resize(rows: Int, cols: Int) {
    let size = TerminalControl.clamped(rows: rows, cols: cols)
    guard size != viewSize else { return }
    viewSize = size
    inputs?.yield(.size(size))
  }

  /// Reads the terminal shown while the calling task runs, the pane open: `sink` gets the
  /// output's events in order, each reading starting with a reset. Returns once the task is
  /// cancelled; a second call while one runs returns at once.
  func run(_ sink: @escaping @MainActor @Sendable (TerminalEvent) -> Void) async {
    guard inputs == nil else { return }
    let (stream, continuation) = AsyncStream.makeStream(of: PaneInput.self)
    inputs = continuation
    var reader = begin(sink)
    await withTaskCancellationHandler {
      for await input in stream {
        reader = await handle(input, reader: reader, sink: sink)
      }
    } onCancel: {
      continuation.finish()
    }
    reader?.task.cancel()
    inputs = nil
    readingNumber += 1
    reading = .closed
  }

  /// Starts a control reading the terminal shown, if any; the reading started.
  private func begin(_ sink: @escaping @MainActor @Sendable (TerminalEvent) -> Void) -> Reader? {
    readingNumber += 1
    guard let terminal else {
      reading = .noTerminal
      return nil
    }
    let number = readingNumber
    let control = TerminalControl(
      terminal: terminal,
      selection: selection,
      service: AnsweredReads(service: service) { [weak self] in
        await self?.answered(number)
      },
      retryDelay: retryDelay,
      sleep: sleep
    )
    reading = .reading
    let size = viewSize
    let task = Task {
      if let size {
        await control.resize(rows: size.rows, cols: size.cols)
      }
      await control.run { [weak self] event in
        await self?.receive(event, from: number, sink: sink)
      }
    }
    return Reader(control: control, task: task, number: number)
  }

  /// Hands `input` to the control reading, or starts another reading when another terminal is
  /// shown, or the reading stopped for a reason the terminal's update may end; the reading after.
  private func handle(
    _ input: PaneInput,
    reader: Reader?,
    sink: @escaping @MainActor @Sendable (TerminalEvent) -> Void
  ) async -> Reader? {
    switch input {
    case .keys(let data):
      guard let reader else {
        unsentBytes += data.count
        return nil
      }
      _ = await reader.control.type(data)
      await note(reader)
      return reader
    case .size(let size):
      guard let reader else { return nil }
      await reader.control.resize(rows: size.rows, cols: size.cols)
      await note(reader)
      return reader
    case .shown:
      if let reader, let terminal, terminal.terminalID == reader.control.terminalID,
        !readsAgain
      {
        await reader.control.update(terminal: terminal, selection: selection)
        await note(reader)
        return reader
      }
      reader?.task.cancel()
      return begin(sink)
    }
  }

  /// Whether the reading stopped for a reason the terminal's next update may end: the host did
  /// not show the terminal, refused the read, or the read could not be sent.
  private var readsAgain: Bool {
    switch reading {
    case .stopped(.notShown), .stopped(.refused), .stopped(.unsendable):
      return true
    default:
      return false
    }
  }

  /// Takes `reader`'s counts, after a call that may have changed them.
  private func note(_ reader: Reader) async {
    let counts = await reader.control.report
    if reader.number == readingNumber {
      report = counts
    }
  }

  /// Takes an event of the reading `number`, unless another reading replaced it.
  private func receive(
    _ event: TerminalEvent,
    from number: Int,
    sink: @MainActor (TerminalEvent) -> Void
  ) {
    guard number == readingNumber else { return }
    switch event {
    case .reset, .screen, .output, .missed:
      reading = .reading
      sink(event)
    case .readFailure(let problem):
      reading = .retrying(problem)
    case .stopped(let stop):
      reading = .stopped(stop)
    case .report(let counts):
      report = counts
    }
  }

  /// Notes that an output read of the reading `number` was answered: a reading that was retrying
  /// reads again.
  private func answered(_ number: Int) {
    guard number == readingNumber, case .retrying = reading else { return }
    reading = .reading
  }

  /// What reaches the control, in the order it came.
  private enum PaneInput: Sendable {
    /// Keys typed.
    case keys(Data)

    /// The window size asked for.
    case size(TerminalSize)

    /// The terminal shown or the selection changed.
    case shown
  }

  /// A control reading one terminal, the task running it, and the reading's number.
  private struct Reader {
    let control: TerminalControl
    let task: Task<Void, Never>
    let number: Int
  }

  // MARK: - What the pane shows

  /// The pane's title: the agent's terminal and, for a Claude terminal, its place in the
  /// selection.
  var title: String {
    let name = agent == .codex ? "Codex terminal" : "Claude terminal"
    guard let terminal, agent == .claude else { return name }
    switch terminal.role {
    case .known(.selected):
      return name + " (selected)"
    case .known(.activating):
      return name + " (activating, not yet selected)"
    case .known(.history):
      return name + " (history)"
    case .known(.noRole):
      return name
    case .unknown(let text):
      return name + " (\(text))"
    }
  }

  /// The terminal's status and the host's reason for it, shown beside the pane: exit, detach and
  /// connectivity among them.
  var statusText: String {
    guard let terminal else {
      return "The host shows no \(agent == .codex ? "Codex" : "Claude") terminal."
    }
    let words: String
    switch terminal.status {
    case .known(.starting):
      words = "Starting"
    case .known(.notReady):
      words = "Running, not yet known to be ready"
    case .known(.ready):
      words = "Ready"
    case .known(.turnRunning):
      words = "A turn is running"
    case .known(.frozen):
      words = "Frozen"
    case .known(.offSelection):
      words = "Speaks for another session than the selected one"
    case .known(.ending):
      words = "Ending"
    case .known(.ended):
      words = "Ended"
    case .known(.unavailable):
      words = "Unavailable"
    case .known(.detached):
      words = "Detached"
    case .known(.connectionLost):
      words = "The host lost its link to the terminal"
    case .known(.noProcess):
      words = "No process"
    case .unknown(let text):
      words = "Reported as \(text)"
    }
    return words + (terminal.reason.map { ": \($0)" } ?? "") + "."
  }

  /// Who holds the terminal's input, and since when; `nil` while no terminal is shown.
  var writerText: String? {
    guard let writer = terminal?.writer else { return nil }
    let who: String
    switch writer.owner {
    case .human:
      who = "you"
    case .codex:
      who = "Codex"
    case .nobody:
      return "No one holds the terminal's input."
    }
    let label = writer.label.isEmpty ? "" : " (\(writer.label))"
    return "Input held by \(who)\(label) since \(times.instant(writer.since))."
  }

  /// Why your keys reach no terminal now, if they do not: the pane is then read-only.
  var readOnlyText: String? {
    guard let terminal else { return "Read-only: the host shows no terminal." }
    guard terminal.offers.commands.contains(.terminalInput) else {
      switch terminal.writer.owner {
      case .codex:
        return "Read-only: Codex holds this terminal's input."
      case .nobody:
        return "Read-only: no one holds this terminal's input."
      case .human:
        return "Read-only: the terminal takes no input now."
      }
    }
    if case .unavailable(let reason) = TerminalFence(terminal: terminal, selection: selection) {
      return "Read-only: \(TerminalRefusal.unfenced(reason))."
    }
    return nil
  }

  /// Where the reading stands, in one sentence.
  var readingText: String {
    switch reading {
    case .closed:
      return "Not reading: the pane is closed."
    case .noTerminal:
      return "Waiting for the host to show a terminal."
    case .reading:
      return "Reading the terminal's output."
    case .retrying(let problem):
      return "A read failed and is made again: \(problem)"
    case .stopped(.ended):
      return "The terminal's output ended."
    case .stopped(.notShown(let refusal)):
      return "Stopped: the host does not show this terminal (\(refusal.message)); it is read "
        + "again at its next update."
    case .stopped(.refused(let refusal)):
      return "Stopped: the host refused the read (\(refusal.message)); the terminal is read "
        + "again at its next update."
    case .stopped(.expired(let refusal, let offset)):
      return "The output from byte \(offset) expired (\(refusal.message)); reading goes on once "
        + "the terminal's earliest byte is past it."
    case .stopped(.unsendable(let reason)):
      return "Stopped: the read cannot be sent (\(reason)); the terminal is read again at its "
        + "next update."
    }
  }

  /// What became of your input, in one sentence; `nil` before any was typed.
  var inputText: String? {
    var parts: [String] = []
    if let report, report.typedBytes + report.droppedBytes > 0 {
      parts.append(
        "Input bytes: \(report.typedBytes) typed, \(report.appliedBytes) applied, "
          + "\(report.waitingBytes) waiting, \(report.refusedBytes) refused, "
          + "\(report.unknownBytes) delivery unknown, \(report.droppedBytes) dropped unsent")
    }
    if unsentBytes > 0 {
      parts.append(
        "\(Self.counted(unsentBytes, "byte")) typed while the pane could not send them")
    }
    return parts.isEmpty ? nil : parts.joined(separator: "; ") + "."
  }

  /// The output's gaps and missed bytes, in one sentence; `nil` while there were none.
  var outputText: String? {
    guard let report, report.gaps + report.missedBytes > 0 else { return nil }
    return "Output: \(Self.counted(report.gaps, "gap")) drawn from the terminal's screen, "
      + "\(Self.counted(report.missedBytes, "byte")) missed."
  }

  /// The window's size, and the size asked for while it differs; `nil` before either is known.
  var sizeText: String? {
    guard let report else { return viewSize.map { "Window \($0) asked." } }
    var text = "Window \(report.appliedSize)"
    if let wanted = report.wantedSize {
      text += ", \(wanted) asked"
      if report.sizeHeld {
        text += ", held until the terminal's next update"
      }
    }
    return text + "."
  }

  /// The last thing that did not go as asked, if any.
  var problemText: String? {
    report?.lastProblem
  }

  /// `count` and `noun`, the noun plural unless the count is one.
  nonisolated static func counted(_ count: Int, _ noun: String) -> String {
    "\(count) \(noun)\(count == 1 ? "" : "s")"
  }
}

/// A terminal service that tells its pane each time an output read is answered, before the
/// control sees the answer, so that a pane whose read failed shows when it reads again.
private struct AnsweredReads: TerminalService {
  /// The service called.
  let service: any TerminalService

  /// Called once an output read is answered.
  let answered: @Sendable () async -> Void

  func submitCommand(_ body: Data) async throws -> HostReply<CommandOutcome> {
    try await service.submitCommand(body)
  }

  func outcome(of requestID: String) async throws -> HostReply<CommandOutcome> {
    try await service.outcome(of: requestID)
  }

  func terminalOutput(id terminalID: String, offset: Int, wait: Int) async throws
    -> HostReply<TerminalChunk>
  {
    let reply = try await service.terminalOutput(id: terminalID, offset: offset, wait: wait)
    await answered()
    return reply
  }
}

/// The app's view of the host: where it stands with the host, the host's hello, the host's state,
/// kept current by following the host's status channel, R2's task events from its events channel,
/// and the two terminal panes.
///
/// The model keeps nothing the host does not hold: every snapshot replaces its state whole, and
/// each status item then updates it. The monitor key is read before the first call and again
/// whenever the host answers `401`, so a key the operator rotated is used from the next call on;
/// until a key can be read, the file is read again after each retry delay. The channel follower
/// tries a failed call again.
@MainActor
@Observable
final class AppModel {
  /// The channels the model follows: the host's state and R2's task events.
  static let channels: [Channel] = [.status, .events]

  /// The most rows the reports view keeps; the oldest go first.
  nonisolated static let reportsKept = 1_000

  /// The most characters of a payload a reports row shows.
  nonisolated static let reportDetailLength = 160

  /// The variable naming the host's monitor address, the host's own.
  nonisolated static let addressVariable = "ORBITAL_HOST_MONITOR_ADDRESS"

  /// The text shown for a value the host has not given yet.
  static let notKnown = "not known yet"

  /// The text shown for a value the host gave as absent.
  static let absent = "none"

  /// The host's monitor address, `host:port`.
  let address: String

  /// The monitor key's file.
  let keyPath: String

  /// How times are shown: in your zone, with UTC beside it.
  let times: TimeFormatting

  /// Where the app stands with the host.
  private(set) var connection = ConnectionState.notStarted

  /// When the last verified answer arrived.
  private(set) var lastAnswerAt: Date?

  /// Why the key file was last refused while a key read before stays in use; `nil` while no key
  /// has been read, since the connection then says why. The file is read again after each retry
  /// delay while it is refused, so that this ends once the file is mended.
  private(set) var keyProblem: String?

  /// The host's hello, once read; read again when another host instance answers.
  private(set) var hello: HostReply<Hello>?

  /// The host's state, once a snapshot has arrived.
  private(set) var state: HostState?

  /// The channels the host does not serve, until the next snapshot.
  private(set) var stoppedChannels: Set<Channel> = []

  /// R2's task events the events channel brought, oldest first, at most ``reportsKept``. A
  /// snapshot may skip events, and a mark then stands where it may have.
  private(set) var reports: [ReportEntry] = []

  /// The Codex terminal's pane.
  let codexPane: TerminalPane

  /// The Claude terminal's pane.
  let claudePane: TerminalPane

  /// The pane that has the focus, if any: your keys reach only its terminal.
  private(set) var focusedAgent: Agent?

  private let keyStore: MonitorKeyStore
  private let primitives: any SigningPrimitives
  private let retryDelay: Duration
  private let clock: @Sendable () -> Date
  private let sleep: @Sendable (Duration) async throws -> Void
  private let makeService: @Sendable (String, RequestSigning) throws -> any MonitorService
  private let client: CurrentClient
  @ObservationIgnored private var key: MonitorKey?
  @ObservationIgnored private var generation = 0
  @ObservationIgnored private var running: Task<Void, Never>?
  @ObservationIgnored private var helloReading: Task<Void, Never>?
  @ObservationIgnored private var keyChecking: Task<Void, Never>?
  @ObservationIgnored private var reportCount = 0

  /// A model of the host at `address`, signing with `primitives` under the key in `keyStore`.
  ///
  /// `makeService` builds the client for an address and a key's signing; `retryDelay` paces
  /// every retry, the panes' reads included. `times`, `clock` and `sleep` are injected so that
  /// tests are deterministic.
  init(
    primitives: any SigningPrimitives,
    keyStore: MonitorKeyStore = MonitorKeyStore(),
    address: String = AppModel.configuredAddress(),
    times: TimeFormatting = TimeFormatting(),
    retryDelay: Duration = ChannelFollower.defaultRetryDelay,
    clock: @escaping @Sendable () -> Date = { Date() },
    sleep: @escaping @Sendable (Duration) async throws -> Void = { try await Task.sleep(for: $0) },
    makeService: @escaping @Sendable (String, RequestSigning) throws -> any MonitorService = {
      try HostClient(address: $0, signing: $1)
    }
  ) {
    self.primitives = primitives
    self.keyStore = keyStore
    self.address = address
    keyPath = keyStore.path
    self.times = times
    self.retryDelay = retryDelay
    self.clock = clock
    self.sleep = sleep
    self.makeService = makeService
    let client = CurrentClient()
    self.client = client
    codexPane = TerminalPane(
      agent: .codex, service: client, times: times, retryDelay: retryDelay, sleep: sleep)
    claudePane = TerminalPane(
      agent: .claude, service: client, times: times, retryDelay: retryDelay, sleep: sleep)
  }

  /// The monitor address `environment` names, as the host reads it, else the host's default.
  ///
  /// The host splits `host:port` at its last colon and takes an IPv6 host with or without
  /// brackets; one given without them is put in brackets here, as a URL needs them.
  nonisolated static func configuredAddress(
    environment: [String: String] = ProcessInfo.processInfo.environment
  ) -> String {
    guard let configured = hostSetting(addressVariable, in: environment) else {
      return HostClient.defaultAddress
    }
    guard let colon = configured.lastIndex(of: ":") else { return configured }
    let host = configured[..<colon]
    guard host.contains(":"), !(host.hasPrefix("[") && host.hasSuffix("]")) else {
      return configured
    }
    return "[\(host)]\(configured[colon...])"
  }

  /// Whether `problem` is the host's `401`. It is verified when only the request's signature
  /// failed, and unverifiable when the host signs with another key than the app's.
  nonisolated static func isUnauthorized(_ problem: HostClientError) -> Bool {
    switch problem {
    case .unverified(let status):
      return status == 401
    case .refused(let refusal, _):
      return refusal.status == 401
    default:
      return false
    }
  }

  /// Starts following the host; does nothing while it is already followed.
  func start() {
    guard running == nil else { return }
    generation += 1
    let generation = self.generation
    connection = .connecting
    running = Task { await self.run(generation: generation) }
  }

  /// Stops following the host. Nothing changes on the host.
  func stop() {
    generation += 1
    running?.cancel()
    running = nil
    helloReading?.cancel()
    helloReading = nil
    keyChecking?.cancel()
    keyChecking = nil
    connection = .notStarted
  }

  // MARK: - Following the host

  /// Reads the key until one is in use, then follows the host until cancelled.
  private func run(generation: Int) async {
    while !Task.isCancelled {
      if await useKeyFile() {
        break
      }
      if case .unusableAddress = connection {
        return
      }
      guard (try? await sleep(retryDelay)) != nil else { return }
    }
    guard !Task.isCancelled else { return }
    let follower = ChannelFollower(
      service: client,
      channels: Self.channels,
      retryDelay: retryDelay,
      sleep: sleep
    )
    let deliver: @Sendable (FollowerEvent) async -> Void = { [weak self] event in
      await self?.receive(event, generation: generation)
    }
    await follower.run(deliver)
  }

  /// Reads the key file and, when it holds another key than the one in use, signs with that key
  /// from the next call on.
  ///
  /// - Returns: Whether a key is in use.
  private func useKeyFile() async -> Bool {
    let read: MonitorKey
    do {
      read = try keyStore.load()
    } catch {
      let problem = String(describing: error)
      if key == nil {
        connection = .noKey(problem: problem)
      } else {
        keyProblem = problem
        checkKeyFile()
      }
      return key != nil
    }
    keyProblem = nil
    if let key, key.bytes == read.bytes {
      return true
    }
    let service: any MonitorService
    do {
      service = try makeService(address, RequestSigning(key: read, primitives: primitives))
    } catch HostClientError.unsendable(let reason) {
      connection = .unusableAddress(problem: reason)
      return false
    } catch {
      connection = .unusableAddress(problem: String(describing: error))
      return false
    }
    key = read
    await client.use(service)
    if case .noKey = connection {
      connection = .connecting
    }
    return true
  }

  /// Reads the key file again after each retry delay while it is refused, until it is read or
  /// the run stops. Only `keyProblem` follows the file here: the key in use stays, since the host
  /// may still accept it, and its next `401` brings in the file's key.
  private func checkKeyFile() {
    guard keyChecking == nil else { return }
    let generation = self.generation
    keyChecking = Task {
      while !Task.isCancelled, generation == self.generation, keyProblem != nil {
        guard (try? await sleep(retryDelay)) != nil, generation == self.generation else { break }
        do {
          _ = try keyStore.load()
          keyProblem = nil
        } catch {
          keyProblem = String(describing: error)
        }
      }
      if generation == self.generation {
        keyChecking = nil
      }
    }
  }

  /// Takes one of the follower's events, unless it comes from a run since stopped.
  private func receive(_ event: FollowerEvent, generation: Int) async {
    guard generation == self.generation else { return }
    let now = clock()
    switch event {
    case .snapshot(let snapshot, let instance, let reason):
      state = HostState(snapshot)
      stoppedChannels = []
      markSkippedReports(reason)
      showTerminals()
      answered(by: instance, at: now)
    case .page(let page, let instance):
      switch page.items {
      case .status(let items):
        if var updated = state {
          for item in items {
            updated.apply(item)
          }
          state = updated
          showTerminals()
        }
      case .events(let items):
        addReports(items)
      case .codex:
        break
      }
      answered(by: instance, at: now)
    case .failure(let problem, _):
      if case .failing(_, let since) = connection {
        connection = .failing(problem: problem, since: since)
      } else {
        connection = .failing(problem: problem, since: now)
      }
      if Self.isUnauthorized(problem) {
        _ = await useKeyFile()
      }
    case .stopped(let channel):
      stoppedChannels.insert(channel)
    }
  }

  /// Notes a verified answer from the host instance `instance`, and reads its hello unless
  /// already read.
  private func answered(by instance: String, at now: Date) {
    lastAnswerAt = now
    switch connection {
    case .connected(let current, _) where current == instance:
      break
    default:
      connection = .connected(instance: instance, since: now)
    }
    if hello?.hostInstanceID != instance {
      readHello()
    }
  }

  /// Reads the host's hello, trying again after the retry delay until it arrives or the run
  /// stops. A hello an earlier instance answered after the host restarted is not kept (the
  /// instance followed now is neither the one that answered nor the one followed when the read
  /// began): the hello is read again from the instance followed now.
  private func readHello() {
    guard helloReading == nil else { return }
    let generation = self.generation
    helloReading = Task {
      while !Task.isCancelled {
        let began = followedInstance
        do {
          let reply = try await client.hello()
          guard generation == self.generation else { break }
          if let now = followedInstance, now != reply.hostInstanceID, now != began {
            continue
          }
          hello = reply
          break
        } catch {
          guard !(error is CancellationError), !Task.isCancelled else { break }
          guard (try? await sleep(retryDelay)) != nil else { break }
        }
      }
      if generation == self.generation {
        helloReading = nil
      }
    }
  }

  /// The host instance whose answers the model follows now, while connected.
  private var followedInstance: String? {
    if case .connected(let instance, _) = connection {
      return instance
    }
    return nil
  }

  // MARK: - Panes and reports

  /// The pane of `agent`'s terminal.
  func pane(_ agent: Agent) -> TerminalPane {
    agent == .codex ? codexPane : claudePane
  }

  /// Gives `agent`'s pane the focus, taking it from the other.
  func focus(_ agent: Agent) {
    focusedAgent = agent
    codexPane.isFocused = agent == .codex
    claudePane.isFocused = agent == .claude
  }

  /// Takes the focus from `agent`'s pane, if it has it.
  func unfocus(_ agent: Agent) {
    guard focusedAgent == agent else { return }
    focusedAgent = nil
    pane(agent).isFocused = false
  }

  /// The terminal `agent`'s pane shows in `state`: the selected one, else one whose process has
  /// not ended, else the last one the host lists.
  nonisolated static func shownTerminal(of agent: Agent, in state: HostState?) -> TerminalState? {
    let terminals = state?.terminals.filter { $0.agent == agent } ?? []
    return terminals.first { $0.role == .known(.selected) }
      ?? terminals.first { $0.status != .known(.ended) }
      ?? terminals.last
  }

  /// Gives each pane the terminal it shows now, with the selection.
  private func showTerminals() {
    for pane in [codexPane, claudePane] {
      pane.show(Self.shownTerminal(of: pane.agent, in: state), selection: state?.selection)
    }
  }

  /// Adds `items` to the reports, the oldest beyond ``reportsKept`` dropped.
  private func addReports(_ items: [TaskEventItem]) {
    guard !items.isEmpty else { return }
    var rows = reports
    for item in items {
      reportCount += 1
      rows.append(.event(item, number: reportCount))
    }
    reports = Self.kept(rows)
  }

  /// Marks where a snapshot read for `reason` may have skipped events: one mark after the last
  /// event shown, none before any.
  private func markSkippedReports(_ reason: SnapshotReason) {
    guard let last = reports.last, case .event = last else { return }
    reportCount += 1
    reports = Self.kept(reports + [.missing(reason: Self.skipText(reason), number: reportCount)])
  }

  /// The newest ``reportsKept`` of `rows`.
  private static func kept(_ rows: [ReportEntry]) -> [ReportEntry] {
    rows.count > reportsKept ? Array(rows.suffix(reportsKept)) : rows
  }

  /// Why a snapshot read for `reason` may have skipped events.
  nonisolated static func skipText(_ reason: SnapshotReason) -> String {
    switch reason {
    case .start:
      return "the app began following the host again, from its state now"
    case .gap(let channel):
      return "the \(channel.rawValue) channel lost items, and the host's state was read again"
    case .hostChanged:
      return "the host restarted, and its state was read again"
    case .cursorRefused(let channel):
      return "the host refused the \(channel.rawValue) channel's cursor, and its state was "
        + "read again"
    case .retry:
      return "the host's state was read again"
    }
  }

  /// How many rows the reports view keeps, while it keeps any.
  var reportsCountText: String? {
    reports.isEmpty ? nil : "\(TerminalPane.counted(reports.count, "row")), the newest last"
  }

  /// The reports view's rows, oldest first.
  var reportLines: [ReportLine] {
    reports.map { entry in
      switch entry {
      case .event(let item, let number):
        return Self.line(item, number: number, times: times)
      case .missing(let reason, let number):
        return ReportLine(
          id: number,
          time: "",
          kind: "Events may be missing here",
          task: "",
          detail: reason,
          full: reason,
          isMark: true
        )
      }
    }
  }

  /// `item` as the reports view's `number`th row, its times shown by `times`.
  nonisolated static func line(_ item: TaskEventItem, number: Int, times: TimeFormatting)
    -> ReportLine
  {
    var kind = "\(item.kind.rawValue) from \(item.origin.rawValue)"
    if item.late {
      kind += ", late"
    }
    if item.compacted {
      kind += ", compacted"
    }
    let payload = compactJSON(.object(item.payload))
    let detail =
      payload.count > reportDetailLength
      ? String(payload.prefix(reportDetailLength - 3)) + "..." : payload
    return ReportLine(
      id: number,
      time: times.instant(item.at),
      kind: kind,
      task: short(item.taskID),
      detail: detail,
      full: "task \(item.taskID), event \(item.eventID), seq \(item.seq): \(payload)",
      isMark: false
    )
  }

  /// `value` as compact JSON, its keys sorted.
  nonisolated static func compactJSON(_ value: JSONValue) -> String {
    guard let data = try? JSONCoding.makeEncoder().encode(value) else { return "?" }
    return String(decoding: data, as: UTF8.self)
  }

  // MARK: - What the panels show

  /// The header's items: the host, engagement, workspace, Codex thread, Claude session, and the
  /// running task's deadline. A value of a part the host has not given is not known yet; "none"
  /// is for a value it gave as absent.
  var contextItems: [LabeledValue] {
    let name = hello?.message.host.name
    let host = LabeledValue(
      "Host",
      name ?? address,
      detail: name.map { "\($0), monitor at \(address)" } ?? "monitor at \(address)"
    )
    guard let state else {
      let unknown = ["Engagement", "Workspace", "Codex thread", "Claude session", "Deadline"]
      return [host] + unknown.map { LabeledValue($0, Self.notKnown) }
    }
    let running = state.bindings.first(where: { $0.status == .known(.running) })
    let deadline: LabeledValue
    if let task = running, let at = task.deadlineAt {
      deadline = LabeledValue(
        "Deadline", times.instant(at), detail: "task \(task.taskID): \(times.instant(at))")
    } else if running != nil || Self.gives(state, "bindings") {
      deadline = LabeledValue("Deadline", Self.absent)
    } else {
      deadline = LabeledValue("Deadline", Self.notKnown)
    }
    guard let record = state.selection else {
      let unknown = ["Engagement", "Workspace", "Codex thread", "Claude session"]
      return [host] + unknown.map { LabeledValue($0, Self.notKnown) } + [deadline]
    }
    let engagement = record.engagement
    let selected = record.selection
    return [
      host,
      Self.identifier("Engagement", engagement?.engagementID, note: engagement?.label),
      LabeledValue("Workspace", engagement?.workdir ?? Self.absent),
      Self.identifier("Codex thread", engagement?.codexThreadID),
      Self.identifier(
        "Claude session", selected?.claudeSessionID, note: selected.map { "rev \($0.revision)" }),
      deadline,
    ]
  }

  /// The Codex thread the engagement is bound to, cut short, if any.
  var codexThreadText: String? {
    state?.selection?.engagement?.codexThreadID.map { "thread \(Self.short($0))" }
  }

  /// One sentence on where the app stands with the host.
  var connectionText: String {
    switch connection {
    case .notStarted:
      return "Not following the host."
    case .noKey(let problem):
      return "Waiting for the monitor key: \(problem)."
    case .unusableAddress(let problem):
      return "The host address cannot be used: \(problem)."
    case .connecting:
      return "Connecting to \(address)."
    case .connected(let instance, let since):
      let host = Self.short(instance)
      return "Connected to \(address) since \(times.instant(since)), host instance \(host)."
    case .failing(let problem, let since):
      return "Failing since \(times.instant(since)): \(problem)"
    }
  }

  /// The channels the host does not serve, if any, named in one sentence.
  var stoppedText: String? {
    guard !stoppedChannels.isEmpty else { return nil }
    let names = stoppedChannels.map(\.rawValue).sorted().joined(separator: ", ")
    return "Channels the host does not serve: \(names)."
  }

  /// The host's machine and service, from its hello.
  var hostRows: [LabeledValue] {
    guard let hello else { return [LabeledValue("Hello", Self.notKnown)] }
    let message = hello.message
    var system = "\(message.host.os) \(message.host.osVersion)"
    if let macOS = message.host.macosVersion, macOS != message.host.osVersion {
      system += " (macOS \(macOS))"
    }
    let protocols = message.protocols.map { String($0) }.joined(separator: ", ")
    let capabilities = message.capabilities.joined(separator: ", ")
    return [
      LabeledValue("Machine", message.host.name),
      LabeledValue("System", system),
      LabeledValue("Service", "\(message.service), protocol \(protocols)"),
      LabeledValue("Started", times.instant(message.startedAt)),
      LabeledValue("Instance", Self.short(hello.hostInstanceID), detail: hello.hostInstanceID),
      LabeledValue("Capabilities", capabilities.isEmpty ? Self.absent : capabilities),
    ]
  }

  /// The versions the host knows: its latest, else its hello's.
  var versionRows: [LabeledValue] {
    let versions = state?.versions ?? hello?.message.versions
    let rows: [(String, String?)] = [
      ("ORBITAL", versions?.orbital),
      ("Host service", versions?.host),
      ("Launcher", versions?.launcher),
      ("Executor", versions?.executor),
      ("Relay", versions?.relay),
      ("Claude Code", versions?.claudeCLI),
      ("Codex CLI", versions?.codexCLI),
    ]
    return rows.map { LabeledValue($0.0, $0.1 ?? Self.notKnown) }
  }

  /// The sandboxes the host is configured with, from its hello.
  var sandboxRows: [LabeledValue] {
    guard let hello else { return [] }
    return hello.message.sandboxes.enumerated().map { index, sandbox in
      LabeledValue(
        sandbox.role.rawValue,
        "\(sandbox.name ?? "unnamed") at \(sandbox.endpoint)",
        id: "sandbox-\(index)"
      )
    }
  }

  /// What the host's last snapshot said of the part `name`.
  func partText(_ name: String) -> String {
    guard let state else { return "The host's state is not known yet." }
    guard let part = state.parts[name] else { return "The host does not list \(name)." }
    switch part.state {
    case .known(.available):
      return "The host offers \(name)."
    case .known(.unavailable):
      return "The host does not offer \(name): \(part.reason ?? "no reason given")."
    case .unknown(let text):
      return "The host reports \(name) as \(text)."
    }
  }

  /// Whether the host's last snapshot gave the part `name`.
  private static func gives(_ state: HostState, _ name: String) -> Bool {
    guard let part = state.parts[name] else { return false }
    return part.state == .known(.available)
  }

  /// `id` cut to its first eight characters.
  nonisolated static func short(_ id: String) -> String {
    String(id.prefix(8))
  }

  /// A row for an id: cut short and followed by `note`, with the whole id in its tooltip.
  private static func identifier(_ label: String, _ id: String?, note: String? = nil)
    -> LabeledValue
  {
    guard let id else { return LabeledValue(label, absent) }
    let suffix = note.map { " \($0)" } ?? ""
    return LabeledValue(label, short(id) + suffix, detail: id + suffix)
  }
}

/// The client in use, replaced when the monitor key changes. The follower and the terminal
/// controls call through it, so a new key takes effect at the next call, without a new follower,
/// new cursors or new controls.
private actor CurrentClient: MonitorService {
  private var service: (any MonitorService)?

  /// Makes `service` the client in use.
  func use(_ service: any MonitorService) {
    self.service = service
  }

  func hello() async throws -> HostReply<Hello> {
    try await current().hello()
  }

  func snapshot() async throws -> HostReply<Snapshot> {
    try await current().snapshot()
  }

  func page(of channel: Channel, after cursor: String?, wait: Int) async throws
    -> HostReply<ChannelPage>
  {
    try await current().page(of: channel, after: cursor, wait: wait)
  }

  func submitCommand(_ body: Data) async throws -> HostReply<CommandOutcome> {
    try await current().submitCommand(body)
  }

  func outcome(of requestID: String) async throws -> HostReply<CommandOutcome> {
    try await current().outcome(of: requestID)
  }

  func terminalOutput(id terminalID: String, offset: Int, wait: Int) async throws
    -> HostReply<TerminalChunk>
  {
    try await current().terminalOutput(id: terminalID, offset: offset, wait: wait)
  }

  /// The client in use; none before a key is read.
  private func current() throws -> any MonitorService {
    guard let service else {
      throw HostClientError.unsendable("no monitor key has been read")
    }
    return service
  }
}
