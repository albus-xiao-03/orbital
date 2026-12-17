import Foundation
import PackagePlugin

/// `swift package bundle-app`: builds `OrbitalMonitor` in release, assembles
/// `ORBITAL Monitor.app` in the plugin's work directory, signs it ad hoc and prints its path.
@main
struct BundleAppPlugin: CommandPlugin {
  func performCommand(context: PluginContext, arguments: [String]) async throws {
    print("Building OrbitalMonitor in release...")
    let parameters = PackageManager.BuildParameters(configuration: .release, logging: .concise)
    let result = try packageManager.build(.product("OrbitalMonitor"), parameters: parameters)
    guard result.succeeded else {
      print(result.logText)
      throw BundleError("The release build of OrbitalMonitor failed; its log is above.")
    }
    guard let executable = result.builtArtifacts.first(where: { $0.kind == .executable }) else {
      throw BundleError("The release build reported no OrbitalMonitor executable.")
    }

    // ORBITAL Monitor.app/Contents/Info.plist and Contents/MacOS/OrbitalMonitor, made afresh.
    let app = context.pluginWorkDirectoryURL.appendingPathComponent("ORBITAL Monitor.app")
    let contents = app.appendingPathComponent("Contents")
    let macOS = contents.appendingPathComponent("MacOS")
    let files = FileManager.default
    if files.fileExists(atPath: app.path) {
      try files.removeItem(at: app)
    }
    try files.createDirectory(at: macOS, withIntermediateDirectories: true)
    let name = executable.url.lastPathComponent
    try files.copyItem(at: executable.url, to: macOS.appendingPathComponent(name))
    let plist = context.package.directoryURL.appendingPathComponent("OrbitalMonitor/Info.plist")
    try files.copyItem(at: plist, to: contents.appendingPathComponent("Info.plist"))
    signAdHoc(app)
    print("ORBITAL Monitor.app is at:")
    print(app.path)
  }

  /// Signs the bundle ad hoc, which seals its Info.plist into the signature. If codesign fails,
  /// a warning says so and the bundle is kept: on the Mac that built it, it still launches.
  private func signAdHoc(_ app: URL) {
    let codesign = Process()
    codesign.executableURL = URL(fileURLWithPath: "/usr/bin/codesign")
    codesign.arguments = ["--force", "--sign", "-", app.path]
    var failure: String?
    do {
      try codesign.run()
      codesign.waitUntilExit()
      if codesign.terminationStatus != 0 {
        failure = "codesign exited with status \(codesign.terminationStatus)"
      }
    } catch {
      failure = "codesign did not start (\(error))"
    }
    if let failure {
      Diagnostics.warning("\(failure); the app bundle is not signed.")
    }
  }
}

/// A bundling failure; `swift package` reports its description as the command's error.
private struct BundleError: Error, CustomStringConvertible {
  let description: String

  init(_ description: String) {
    self.description = description
  }
}
