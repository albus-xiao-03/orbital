import AppKit
import SwiftUI

/// ORBITAL Monitor. Its only scene is a diagnostics window whose terminal runs a local login
/// shell, which checks SwiftTerm on this Mac.
@main
struct OrbitalMonitorApp: App {
  @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate

  var body: some Scene {
    Window("ORBITAL Monitor Diagnostics", id: "diagnostics") {
      TerminalSmokeView()
    }
    .defaultSize(width: 900, height: 560)
  }
}

/// Makes the app a regular app that comes to the front, also when it runs as a bare executable
/// (from Xcode or `swift run`), so that its window takes keyboard input; quits with its window.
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
