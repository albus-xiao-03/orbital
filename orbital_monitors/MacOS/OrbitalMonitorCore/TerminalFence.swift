import Foundation

/// The fence a command for a terminal carries (plan R3 6.6), as the app can build it from what it
/// shows: none for the Codex terminal, the five values for a Claude terminal, or why those cannot
/// be built now.
///
/// The fence is what you saw: the session the terminal's process speaks for, the terminal, its
/// exact process incarnation, the selection's revision and the writer's generation. The terminal's
/// state carries no selection revision, so the revision is the selection's, and a fence is built
/// only while the selection names the terminal's session: for any other session no revision of its
/// selection was shown. The host refuses any difference from the terminal's own values
/// (`denied: stale_fence`), and the terminal's owner checks them again before applying a command.
public enum TerminalFence: Hashable, Sendable {
  /// The Codex terminal, whose commands carry no fence.
  case unfenced

  /// A Claude terminal's five values.
  case fence(Fence)

  /// A Claude terminal whose fence cannot be built now, for the reason given.
  case unavailable(Unavailable)

  /// Why a Claude terminal's fence cannot be built now.
  public enum Unavailable: Hashable, Sendable {
    /// The terminal names no process incarnation: its process has not started.
    case noProcess

    /// The terminal names no Claude session.
    case noSession

    /// No session is selected.
    case noSelection

    /// The selection names another session than the terminal's.
    case offSelection
  }

  /// The fence of a command for `terminal`, with the selection shown beside it (`nil` before the
  /// host published one).
  public init(terminal: TerminalState, selection: SelectionView?) {
    switch terminal.agent {
    case .codex:
      self = .unfenced
    case .claude:
      guard let process = terminal.process else {
        self = .unavailable(.noProcess)
        return
      }
      guard let session = terminal.claudeSessionID else {
        self = .unavailable(.noSession)
        return
      }
      guard let selected = selection?.selection else {
        self = .unavailable(.noSelection)
        return
      }
      guard selected.claudeSessionID == session else {
        self = .unavailable(.offSelection)
        return
      }
      self = .fence(
        Fence(
          claudeSessionID: session,
          terminalID: terminal.terminalID,
          process: process,
          selectionRevision: selected.revision,
          writerGeneration: terminal.writer.generation
        )
      )
    }
  }
}
