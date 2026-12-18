import Foundation
import Observation
import OrbitalMonitorCore

/// The calls the app makes to the host: its hello, and the channel follower's two.
protocol MonitorService: ChannelService {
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

/// The app's view of the host: where it stands with the host, the host's hello, and the host's
/// state, kept current by following the host's status channel.
///
/// The model keeps nothing the host does not hold: every snapshot replaces its state whole, and
/// each status item then updates it. The monitor key is read before the first call and again
/// whenever the host answers `401`, so a key the operator rotated is used from the next call on;
/// until a key can be read, the file is read again after each retry delay. The channel follower
/// tries a failed call again.
@MainActor
@Observable
final class AppModel {
  /// The channels the model follows.
  static let channels: [Channel] = [.status]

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

  private let keyStore: MonitorKeyStore
  private let primitives: any SigningPrimitives
  private let retryDelay: Duration
  private let clock: @Sendable () -> Date
  private let sleep: @Sendable (Duration) async throws -> Void
  private let makeService: @Sendable (String, RequestSigning) throws -> any MonitorService
  private let client = CurrentClient()
  @ObservationIgnored private var key: MonitorKey?
  @ObservationIgnored private var generation = 0
  @ObservationIgnored private var running: Task<Void, Never>?
  @ObservationIgnored private var helloReading: Task<Void, Never>?
  @ObservationIgnored private var keyChecking: Task<Void, Never>?

  /// A model of the host at `address`, signing with `primitives` under the key in `keyStore`.
  ///
  /// `makeService` builds the client for an address and a key's signing; `retryDelay` paces
  /// every retry. `times`, `clock` and `sleep` are injected so that tests are deterministic.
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
    case .snapshot(let snapshot, let instance, _):
      state = HostState(snapshot)
      stoppedChannels = []
      answered(by: instance, at: now)
    case .page(let page, let instance):
      if case .status(let items) = page.items, var updated = state {
        for item in items {
          updated.apply(item)
        }
        state = updated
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
  static func short(_ id: String) -> String {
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

/// The client in use, replaced when the monitor key changes. The follower calls through it, so a
/// new key takes effect at the next call, without a new follower or new cursors.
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

  /// The client in use; none before a key is read.
  private func current() throws -> any MonitorService {
    guard let service else {
      throw HostClientError.unsendable("no monitor key has been read")
    }
    return service
  }
}
