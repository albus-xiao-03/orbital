import AppKit
import SwiftUI

/// ORBITAL Monitor. Its workspace window, which opens at launch, follows the host through its
/// monitor interface. Its diagnostics window, opened from the Window menu, runs a local login
/// shell in a terminal, which checks SwiftTerm on this Mac.
@main
struct OrbitalMonitorApp: App {
  @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
  @State private var model = AppModel(primitives: CryptoKitSigner())

  var body: some Scene {
    Window("ORBITAL Monitor", id: "workspace") {
      WorkspaceView()
        .environment(model)
    }
    .defaultSize(width: 1280, height: 800)

    Window("ORBITAL Monitor Diagnostics", id: "diagnostics") {
      TerminalSmokeView()
    }
    .defaultSize(width: 900, height: 560)
  }
}

/// Makes the app a regular app that comes to the front, also when it runs as a bare executable
/// (from Xcode or `swift run`), so that its windows take keyboard input; quits once its last
/// window is closed. Quitting the app does not stop the host.
@MainActor
private final class AppDelegate: NSObject, NSApplicationDelegate {
  func applicationDidFinishLaunching(_ notification: Notification) {
    NSApplication.shared.setActivationPolicy(.regular)
    NSApplication.shared.activate()
  }

  func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
    true
  }
}
