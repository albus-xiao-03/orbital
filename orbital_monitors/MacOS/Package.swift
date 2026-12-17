// swift-tools-version:6.0

import PackageDescription

// The platform-neutral core, declared on every platform: on Linux it is all the package holds,
// so building it resolves and downloads nothing.
let package = Package(
  name: "OrbitalMonitor",
  platforms: [.macOS(.v14)],
  products: [.library(name: "OrbitalMonitorCore", targets: ["OrbitalMonitorCore"])],
  targets: [.target(name: "OrbitalMonitorCore", path: "OrbitalMonitorCore")]
)

// The app, its one third-party dependency (SwiftTerm, pinned to an exact version) and the
// command plugin that bundles the app, declared only on macOS.
#if os(macOS)
  package.dependencies += [
    .package(url: "https://github.com/migueldeicaza/SwiftTerm", exact: "1.21.0")
  ]
  package.products += [.executable(name: "OrbitalMonitor", targets: ["OrbitalMonitor"])]
  package.targets += [
    .executableTarget(
      name: "OrbitalMonitor",
      dependencies: [
        "OrbitalMonitorCore",
        .product(name: "SwiftTerm", package: "SwiftTerm"),
      ],
      path: "OrbitalMonitor",
      exclude: ["Info.plist"]
    ),
    .plugin(
      name: "BundleApp",
      capability: .command(
        intent: .custom(verb: "bundle-app", description: "Build ORBITAL Monitor.app")
      ),
      path: "BundleApp"
    ),
  ]
#endif
