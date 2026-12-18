import Foundation

/// The two calls the channel follower makes to the host.
public protocol ChannelService: Sendable {
  /// Reads the host's snapshot; see ``HostClient/snapshot()``.
  func snapshot() async throws -> HostReply<Snapshot>

  /// Reads a page of a channel; see ``HostClient/page(of:after:wait:)``.
  func page(of channel: Channel, after cursor: String?, wait: Int) async throws
    -> HostReply<ChannelPage>
}

extension HostClient: ChannelService {}

/// Why the follower loaded a snapshot.
public enum SnapshotReason: Hashable, Sendable {
  /// The follower's first snapshot.
  case start

  /// A channel reported a gap: items between its cursor and its next page were lost.
  case gap(Channel)

  /// Another host instance answered: the host restarted, and every cursor was dropped.
  case hostChanged

  /// The host refused a channel's cursor, or the cursor could not be sent.
  case cursorRefused(Channel)

  /// Every channel had stopped, and the follower looked again.
  case retry
}

/// What the follower reports.
public enum FollowerEvent: Hashable, Sendable {
  /// A snapshot: the state to show, replaced whole. Every channel then continues from the
  /// snapshot's cursor for it.
  case snapshot(Snapshot, hostInstanceID: String, reason: SnapshotReason)

  /// A channel's next page.
  case page(ChannelPage, hostInstanceID: String)

  /// A call failed; the follower tries again after its delay. `channel` is `nil` for the
  /// snapshot.
  case failure(HostClientError, channel: Channel?)

  /// The host does not serve `channel`; the follower stops reading it until the next snapshot.
  case stopped(Channel)
}

/// Follows the host's channels: one long-poll per channel, each from its own cursor.
///
/// A snapshot comes first, and each channel is then read from the snapshot's cursor for it. A
/// gap, a refused cursor or another host instance drops every cursor and loads a new snapshot.
/// A failed call is tried again after a fixed delay.
public struct ChannelFollower: Sendable {
  /// The delay before a failed call is tried again, unless configured otherwise.
  public static let defaultRetryDelay: Duration = .seconds(2)

  private let service: any ChannelService
  private let channels: [Channel]
  private let wait: Int
  private let retryDelay: Duration
  private let sleep: @Sendable (Duration) async throws -> Void

  /// A follower of `channels` through `service`, each read waiting up to `wait` seconds for an
  /// item, a failed call tried again after `retryDelay`, waiting with `sleep`.
  ///
  /// A channel named twice is followed once, and a wait outside 0 to 25 seconds is taken as the
  /// nearer of the two.
  public init(
    service: any ChannelService,
    channels: [Channel],
    wait: Int = HostClient.longestWait,
    retryDelay: Duration = ChannelFollower.defaultRetryDelay,
    sleep: @escaping @Sendable (Duration) async throws -> Void = { try await Task.sleep(for: $0) }
  ) {
    var named = Set<Channel>()
    self.service = service
    self.channels = channels.filter { named.insert($0).inserted }
    self.wait = min(max(wait, 0), HostClient.longestWait)
    self.retryDelay = retryDelay
    self.sleep = sleep
  }

  /// Follows the channels until the calling task is cancelled, handing each event to `deliver`.
  ///
  /// `deliver` may be called from several tasks at once, one for each channel. Each channel's
  /// pages arrive in order, and no page read before a snapshot arrives after it.
  public func run(_ deliver: @escaping @Sendable (FollowerEvent) async -> Void) async {
    var reason = SnapshotReason.start
    while let (snapshot, instance) = await loadSnapshot(deliver) {
      await deliver(.snapshot(snapshot, hostInstanceID: instance, reason: reason))
      let starts = channels.compactMap { channel in
        Self.cursor(of: channel, in: snapshot).map { (channel, $0) }
      }
      let end = await withTaskGroup(of: FollowEnd.self) { group -> FollowEnd? in
        for (channel, cursor) in starts {
          group.addTask {
            await follow(channel, from: cursor, instance: instance, deliver)
          }
        }
        for await end in group {
          if case .reload = end {
            group.cancelAll()
            return end
          }
        }
        return nil
      }
      guard !Task.isCancelled else { return }
      switch end {
      case .reload(let cause, let pages):
        reason = cause
        if pages == 0 {
          // Reloading at once again and again would only load the host.
          guard (try? await sleep(retryDelay)) != nil else { return }
        }
      case .stopped, .cancelled, nil:
        reason = .retry
        guard (try? await sleep(retryDelay)) != nil else { return }
      }
    }
  }

  /// The snapshot and the instance that sent it, after as many tries as it takes; `nil` once
  /// the task is cancelled.
  private func loadSnapshot(
    _ deliver: @Sendable (FollowerEvent) async -> Void
  ) async -> (Snapshot, String)? {
    while !Task.isCancelled {
      do {
        let reply = try await service.snapshot()
        return (reply.message, reply.hostInstanceID)
      } catch {
        guard !(error is CancellationError), !Task.isCancelled else { return nil }
        await deliver(.failure(Self.clientError(error), channel: nil))
        guard (try? await sleep(retryDelay)) != nil else { return nil }
      }
    }
    return nil
  }

  /// Reads `channel` from `start`, while `instance` answers, until a snapshot is needed, the
  /// host does not serve the channel, or the task is cancelled.
  private func follow(
    _ channel: Channel,
    from start: String,
    instance: String,
    _ deliver: @Sendable (FollowerEvent) async -> Void
  ) async -> FollowEnd {
    var cursor = start
    var pages = 0
    while !Task.isCancelled {
      do {
        let reply = try await service.page(of: channel, after: cursor, wait: wait)
        if reply.hostInstanceID != instance {
          return .reload(.hostChanged, pages: pages)
        }
        if reply.message.gap {
          return .reload(.gap(channel), pages: pages)
        }
        guard !Task.isCancelled else { return .cancelled }
        await deliver(.page(reply.message, hostInstanceID: instance))
        cursor = reply.message.nextCursor
        pages += 1
      } catch {
        guard !(error is CancellationError), !Task.isCancelled else { return .cancelled }
        let failure = Self.clientError(error)
        switch failure {
        case .refused(_, let answering) where answering != instance:
          return .reload(.hostChanged, pages: pages)
        case .refused(let refusal, _) where refusal.status == 404:
          await deliver(.stopped(channel))
          return .stopped
        case .refused(let refusal, _) where refusal.status == 400:
          await deliver(.failure(failure, channel: channel))
          return .reload(.cursorRefused(channel), pages: pages)
        case .unsendable:
          await deliver(.failure(failure, channel: channel))
          return .reload(.cursorRefused(channel), pages: pages)
        default:
          await deliver(.failure(failure, channel: channel))
          guard (try? await sleep(retryDelay)) != nil else { return .cancelled }
        }
      }
    }
    return .cancelled
  }

  /// The snapshot's cursor for `channel`, or `nil` while the host has none to give.
  static func cursor(of channel: Channel, in snapshot: Snapshot) -> String? {
    switch channel {
    case .status: return snapshot.cursors.status
    case .events: return snapshot.cursors.events
    case .codex: return snapshot.cursors.codex
    }
  }

  /// `error` as a client error; one from elsewhere means the host could not be reached.
  static func clientError(_ error: any Error) -> HostClientError {
    (error as? HostClientError) ?? .unreachable(String(describing: error))
  }
}

/// How one channel's reading ended.
private enum FollowEnd: Sendable {
  /// A snapshot is needed, for `reason`, after `pages` pages were delivered.
  case reload(SnapshotReason, pages: Int)

  /// The host does not serve the channel.
  case stopped

  /// The task was cancelled.
  case cancelled
}
