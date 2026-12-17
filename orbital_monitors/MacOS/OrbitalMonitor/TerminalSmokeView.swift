import AppKit
import SwiftTerm
import SwiftUI

/// The diagnostics window's content: a SwiftTerm terminal running the user's login shell, and a
/// notice below it once the shell has exited.
struct TerminalSmokeView: View {
  @State private var exitNotice: String?

  var body: some View {
    VStack(spacing: 0) {
      LocalShellTerminal { waitStatus in
        exitNotice = Self.notice(forWaitStatus: waitStatus)
      }
      if let exitNotice {
        Text(exitNotice)
          .frame(maxWidth: .infinity, alignment: .leading)
          .padding(8)
          .background(Color.yellow.opacity(0.3))
      }
    }
    .frame(minWidth: 480, minHeight: 300)
  }

  /// The notice for the shell's end. SwiftTerm reports the raw `waitpid` status, so it is decoded
  /// here into the shell's exit status or the signal that ended it.
  private static func notice(forWaitStatus waitStatus: Int32?) -> String {
    guard let waitStatus else { return "The shell has ended; SwiftTerm reported no status." }
    let signal = waitStatus & 0x7f
    guard signal == 0 else { return "The shell was ended by signal \(signal)." }
    return "The shell has exited with status \((waitStatus >> 8) & 0xff)."
  }
}

/// SwiftTerm's `LocalProcessTerminalView` in SwiftUI, running the user's login shell in a
/// pseudo-terminal. The view keeps the scrollback, resizes the pseudo-terminal with itself and
/// pastes through the Edit menu and Command-V.
private struct LocalShellTerminal: NSViewRepresentable {
  /// Called on the main actor with SwiftTerm's raw `waitpid` status once the shell has ended.
  let onExit: @MainActor (Int32?) -> Void

  func makeCoordinator() -> Coordinator {
    Coordinator(onExit: onExit)
  }

  func makeNSView(context: Context) -> LocalProcessTerminalView {
    let terminal = LocalProcessTerminalView(frame: CGRect(x: 0, y: 0, width: 800, height: 480))
    terminal.processDelegate = context.coordinator
    let shell = LoginShell.path()
    // A leading "-" in the program name starts the shell as a login shell.
    terminal.startProcess(
      executable: shell,
      args: [],
      environment: LoginShell.environment(shell: shell),
      execName: "-" + URL(fileURLWithPath: shell).lastPathComponent)
    // Gives the terminal keyboard focus once SwiftUI has placed it in the window.
    Task { @MainActor in
      terminal.window?.makeFirstResponder(terminal)
    }
    return terminal
  }

  func updateNSView(_ nsView: LocalProcessTerminalView, context: Context) {
    context.coordinator.onExit = onExit
  }

  /// Receives SwiftTerm's process callbacks and reports the shell's exit on the main actor.
  @MainActor
  final class Coordinator: LocalProcessTerminalViewDelegate {
    var onExit: @MainActor (Int32?) -> Void

    init(onExit: @escaping @MainActor (Int32?) -> Void) {
      self.onExit = onExit
    }

    // SwiftTerm declares these callbacks without actor isolation (it calls them on the main queue
    // by default, but does not declare it), so they are nonisolated here; the exit report hops
    // to the main actor before it touches any state.
    nonisolated func processTerminated(source: TerminalView, exitCode: Int32?) {
      Task { @MainActor in
        self.onExit(exitCode)
      }
    }

    nonisolated func sizeChanged(source: LocalProcessTerminalView, newCols: Int, newRows: Int) {}

    nonisolated func setTerminalTitle(source: LocalProcessTerminalView, title: String) {}

    nonisolated func hostCurrentDirectoryUpdate(source: TerminalView, directory: String?) {}
  }
}

/// The user's login shell and the environment it starts with.
private enum LoginShell {
  /// The shell of the user's passwd entry, else `$SHELL`, else `/bin/zsh`.
  static func path() -> String {
    var candidates: [String] = []
    if let entry = getpwuid(getuid()), let shell = entry.pointee.pw_shell {
      candidates.append(String(cString: shell))
    }
    if let shell = ProcessInfo.processInfo.environment["SHELL"] {
      candidates.append(shell)
    }
    return candidates.first { FileManager.default.isExecutableFile(atPath: $0) } ?? "/bin/zsh"
  }

  /// The app's environment with what the terminal needs: `TERM=xterm-256color`, true color, the
  /// shell in `SHELL`, and a UTF-8 locale (`LANG=en_US.UTF-8` unless a UTF-8 one is in effect).
  static func environment(shell: String) -> [String] {
    var values = ProcessInfo.processInfo.environment
    values["TERM"] = "xterm-256color"
    values["COLORTERM"] = "truecolor"
    values["SHELL"] = shell
    let locale = values["LC_ALL"] ?? values["LC_CTYPE"] ?? values["LANG"] ?? ""
    if !locale.uppercased().contains("UTF-8") {
      values["LC_ALL"] = nil
      values["LC_CTYPE"] = nil
      values["LANG"] = "en_US.UTF-8"
    }
    return values.map { "\($0.key)=\($0.value)" }.sorted()
  }
}
