import AppKit
import OrbitalMonitorCore
import SwiftTerm
import SwiftUI

/// A SwiftTerm view showing one pane's terminal (plan R3 6.1): fed from the pane's terminal
/// control while it is shown, your keys sent through the pane.
///
/// - **The view's own replies never reach the terminal.** SwiftTerm answers some of what it is fed
///   at once, inside the feed, through the same delegate call as your keys; the terminal's owner
///   answers those queries itself. Each feed runs inside the reply filter's `feeding`, and what the
///   view sends meanwhile is dropped. Its focus reports are dropped too (``PaneTerminalView``).
/// - **What you type in one turn of the main thread goes as one call.** A paste reaches the
///   delegate as its brackets and its text in separate calls; the pane gets them together, so the
///   terminal takes the paste in one request.
/// - **A reset** feeds RIS and clears the scrollback, so that the screen snapshot that stands for
///   expired output, fed next, is not drawn below the old one.
/// - **Scrollback** is 10,000 lines, as the terminal's own screen model keeps.
///
/// The pane is read from when the view is made until it is dismantled: hiding or closing the pane
/// only stops reading.
struct SwiftTermBridge: NSViewRepresentable {
  /// The scrollback the view keeps, in lines.
  static let scrollback = 10_000

  /// RIS, the full reset: ESC c.
  static let fullReset = Data([0x1B, 0x63])

  /// The pane shown.
  let pane: TerminalPane

  /// The model, told when the view gains or loses the focus.
  let model: AppModel

  func makeCoordinator() -> Coordinator {
    Coordinator(pane: pane, model: model)
  }

  func makeNSView(context: Context) -> PaneTerminalView {
    let view = PaneTerminalView(frame: CGRect(x: 0, y: 0, width: 640, height: 400))
    context.coordinator.attach(view)
    return view
  }

  func updateNSView(_ nsView: PaneTerminalView, context: Context) {}

  static func dismantleNSView(_ nsView: PaneTerminalView, coordinator: Coordinator) {
    coordinator.detach()
  }

  /// Feeds the view, sends what you type to the pane, and keeps the pane's size and focus.
  @MainActor
  final class Coordinator: TerminalViewDelegate {
    private let pane: TerminalPane
    private let model: AppModel
    private let filter = OrbitalMonitorCore.TerminalReplyFilter()
    private weak var view: PaneTerminalView?
    private var reading: Task<Void, Never>?
    private var typed = Data()
    private var flushQueued = false

    init(pane: TerminalPane, model: AppModel) {
      self.pane = pane
      self.model = model
    }

    /// Shows the pane's terminal in `view`, and reads it until ``detach()``.
    func attach(_ view: PaneTerminalView) {
      self.view = view
      view.terminalDelegate = self
      view.changeScrollback(SwiftTermBridge.scrollback)
      view.onFocusChange = { [weak self] focused in
        self?.focusChanged(focused)
      }
      let terminal = view.getTerminal()
      pane.resize(rows: terminal.rows, cols: terminal.cols)
      let sink: @MainActor @Sendable (OrbitalMonitorCore.TerminalEvent) -> Void = {
        [weak self] event in
        self?.show(event)
      }
      let pane = self.pane
      reading = Task {
        await pane.run(sink)
      }
    }

    /// Hands the pane what was typed and not yet handed on (the pane sends it as any typing),
    /// then stops reading. Detaching sends the host nothing of its own.
    func detach() {
      flush()
      reading?.cancel()
      reading = nil
      model.unfocus(pane.agent)
      view?.onFocusChange = nil
      view?.terminalDelegate = nil
    }

    /// Shows one event of the pane's reading.
    private func show(_ event: OrbitalMonitorCore.TerminalEvent) {
      guard let view else { return }
      switch event {
      case .reset:
        feed(SwiftTermBridge.fullReset, to: view)
        view.clearScrollback()
      case .screen(let screen):
        feed(screen.data, to: view)
      case .output(let data, _):
        feed(data, to: view)
      case .missed, .readFailure, .stopped, .report:
        break
      }
    }

    /// Feeds `data` to `view`, dropping whatever the view sends meanwhile.
    private func feed(_ data: Data, to view: PaneTerminalView) {
      filter.feeding {
        view.feed(byteArray: [UInt8](data)[...])
      }
    }

    /// Takes what the view sent: dropped if it is the view's reply, else typed, and sent to the
    /// pane with whatever else is typed in this turn of the main thread.
    private func sent(_ data: Data) {
      guard let typed = filter.typed(data) else { return }
      self.typed.append(typed)
      guard !flushQueued else { return }
      flushQueued = true
      Task { @MainActor [weak self] in
        self?.flush()
      }
    }

    /// Sends what was typed to the pane, in one call.
    private func flush() {
      flushQueued = false
      guard !typed.isEmpty else { return }
      let data = typed
      typed = Data()
      pane.type(data)
    }

    /// Moves the model's focus with the view's.
    private func focusChanged(_ focused: Bool) {
      if focused {
        model.focus(pane.agent)
      } else {
        model.unfocus(pane.agent)
      }
    }

    // SwiftTerm declares its delegate without actor isolation and calls it on the main thread:
    // from its feed, which runs only on the main thread here, and from AppKit's events. The
    // calls that touch state assume the main actor, so that the reply filter sees a feed's
    // replies while it runs.

    nonisolated func send(source: TerminalView, data: ArraySlice<UInt8>) {
      let bytes = Data(data)
      MainActor.assumeIsolated {
        sent(bytes)
      }
    }

    nonisolated func sizeChanged(source: TerminalView, newCols: Int, newRows: Int) {
      MainActor.assumeIsolated {
        pane.resize(rows: newRows, cols: newCols)
      }
    }

    nonisolated func setTerminalTitle(source: TerminalView, title: String) {}

    nonisolated func hostCurrentDirectoryUpdate(source: TerminalView, directory: String?) {}

    nonisolated func scrolled(source: TerminalView, position: Double) {}

    nonisolated func rangeChanged(source: TerminalView, startY: Int, endY: Int) {}
  }
}

/// SwiftTerm's view as a pane shows it: it tells the bridge when it gains or loses the focus, and
/// drops its focus reports, which are the view's own messages, not your keys.
///
/// Its mouse reports, sent while a program asks for them, are clicks you made, and go on as typed.
final class PaneTerminalView: TerminalView {
  /// Called with whether the view has the focus, each time it gains or loses it.
  var onFocusChange: ((Bool) -> Void)?

  /// The focus reports dropped so far.
  private(set) var droppedFocusReports = 0

  override var hasFocus: Bool {
    get { super.hasFocus }
    set {
      super.hasFocus = newValue
      onFocusChange?(newValue)
    }
  }

  override func send(source: Terminal, data: ArraySlice<UInt8>) {
    guard !Self.isFocusReport(data) else {
      droppedFocusReports += 1
      return
    }
    super.send(source: source, data: data)
  }

  /// Whether `data` is a focus report: CSI I or CSI O, CSI in its 7-bit or 8-bit form.
  static func isFocusReport(_ data: ArraySlice<UInt8>) -> Bool {
    let bytes = Array(data)
    return bytes == [0x1B, 0x5B, 0x49] || bytes == [0x1B, 0x5B, 0x4F]
      || bytes == [0x9B, 0x49] || bytes == [0x9B, 0x4F]
  }
}
