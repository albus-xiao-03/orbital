import Foundation
import OrbitalMonitorCore

#if canImport(Darwin)
  import Darwin
#elseif canImport(Glibc)
  import Glibc
#endif

/// Why the monitor key could not be read. It names the key file, never the key.
struct MonitorKeyProblem: Error, Equatable, Sendable, CustomStringConvertible {
  let description: String

  init(_ description: String) {
    self.description = description
  }
}

/// The monitor key's file, read as the host reads it.
///
/// The host creates the key at its first start and keeps it across restarts. The file must be a
/// regular file, not a symbolic link, owned by this user, that no one else may read or write
/// (mode 0600 or 0400), holding one line without spaces in at most 4096 bytes of ASCII text; its
/// text must be base64url, padding optional, of at least 32 bytes. Anything else is refused, as
/// the host refuses it. The text is parsed by the core's `MonitorKey`, and no problem reported
/// holds any of it.
///
/// The file is the one `ORBITAL_MONITOR_KEY_FILE` names, as for the host, and otherwise
/// `~/Library/Application Support/ORBITAL/monitor.key`, where the host creates it on macOS. Both
/// are read as the host reads them, so that the app finds the file the host uses.
struct MonitorKeyStore: Sendable {
  /// The variable naming the key file, the host's own.
  static let pathVariable = "ORBITAL_MONITOR_KEY_FILE"

  /// Where the key file is unless the variable names another.
  static let defaultPath = "~/Library/Application Support/ORBITAL/monitor.key"

  /// The longest key file read, in bytes.
  static let longestFile = 4096

  /// The key file's path.
  let path: String

  /// The key file at `path`.
  init(path: String) {
    self.path = path
  }

  /// The key file `environment` names, else the default, as the host reads its path: without
  /// the white space around it, a leading `~` standing for a home directory (`HOME`, else this
  /// user's), and repeated slashes and `.` components dropped.
  init(environment: [String: String] = ProcessInfo.processInfo.environment) {
    let named = hostSetting(Self.pathVariable, in: environment) ?? Self.defaultPath
    path = Self.normalized(Self.expandingHome(named, home: environment["HOME"]))
  }

  /// `path` with a leading `~` or `~name` replaced by that home directory, as the host expands
  /// it: `~` is `home`, else this user's home in the user database, and `~name` is that user's.
  /// Without such a home `path` stays as it is, and is then refused as relative; the host cannot
  /// expand such a path either, and does not start with it.
  static func expandingHome(_ path: String, home: String?) -> String {
    guard path.hasPrefix("~") else { return path }
    let end = path.dropFirst().firstIndex(of: "/") ?? path.endIndex
    let name = String(path[path.index(after: path.startIndex)..<end])
    let found = name.isEmpty ? (home ?? databaseHome(of: nil)) : databaseHome(of: name)
    guard let directory = found else { return path }
    var trimmed = Substring(directory)
    while trimmed.hasSuffix("/") {
      trimmed = trimmed.dropLast()
    }
    let expanded = String(trimmed) + path[end...]
    return expanded.isEmpty ? "/" : expanded
  }

  /// The home directory the user database gives the user `name`, or this process's user when
  /// `name` is `nil`, as the host looks it up; `nil` when the database has no such user.
  static func databaseHome(of name: String?) -> String? {
    var entry = passwd()
    var found: UnsafeMutablePointer<passwd>?
    var size = 1024
    while true {
      let buffer = UnsafeMutablePointer<CChar>.allocate(capacity: size)
      defer { buffer.deallocate() }
      let status: Int32
      if let name {
        status = getpwnam_r(name, &entry, buffer, size, &found)
      } else {
        status = getpwuid_r(getuid(), &entry, buffer, size, &found)
      }
      if status == ERANGE && size < 1 << 20 {
        size *= 2
        continue
      }
      guard status == 0, let found, let directory = found.pointee.pw_dir else { return nil }
      return String(cString: directory)
    }
  }

  /// `path` as the host spells it: repeated slashes, `.` components and a slash at the end
  /// dropped; `..` is kept, and so are exactly two slashes at the start.
  static func normalized(_ path: String) -> String {
    let start: String
    if path.hasPrefix("//") && !path.hasPrefix("///") {
      start = "//"
    } else {
      start = path.hasPrefix("/") ? "/" : ""
    }
    let parts = path.split(separator: "/").filter { $0 != "." }
    guard !parts.isEmpty else { return start.isEmpty ? "." : start }
    return start + parts.joined(separator: "/")
  }

  /// The key the file holds now.
  ///
  /// - Throws: ``MonitorKeyProblem`` when the path is relative, when the file is missing or is
  ///   not a key file only this user may read, or when it holds no usable key.
  func load() throws -> MonitorKey {
    let text = try keyText()
    do {
      return try MonitorKey(text: text)
    } catch {
      throw MonitorKeyProblem("the monitor key \(path) holds no usable key: \(error)")
    }
  }

  /// The one line the file holds, without its line ending. The file is opened without waiting
  /// (`O_NONBLOCK`), so a FIFO at the path is refused as not a regular file instead of holding
  /// this thread until a writer opens it.
  private func keyText() throws -> String {
    guard path.hasPrefix("/") else {
      throw MonitorKeyProblem("the monitor key's path must be absolute, not \(path)")
    }
    let descriptor = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK)
    guard descriptor >= 0 else {
      let code = errno
      guard code != ENOENT else {
        throw MonitorKeyProblem(
          "the monitor key \(path) does not exist; the host creates it at its first start")
      }
      throw MonitorKeyProblem("the monitor key \(path) cannot be opened (\(Self.reason(code)))")
    }
    defer { close(descriptor) }
    var info = stat()
    guard fstat(descriptor, &info) == 0 else {
      let code = errno
      throw MonitorKeyProblem("the monitor key \(path) cannot be examined (\(Self.reason(code)))")
    }
    guard info.st_mode & mode_t(0o170000) == mode_t(0o100000) else {
      throw MonitorKeyProblem("the monitor key \(path) is not a regular file")
    }
    guard info.st_uid == geteuid() else {
      throw MonitorKeyProblem("the monitor key \(path) is not owned by this user")
    }
    guard info.st_mode & mode_t(0o077) == 0 else {
      throw MonitorKeyProblem(
        "the monitor key \(path) must be readable only by its owner (mode 0600)")
    }
    let bytes = try contents(of: descriptor)
    guard bytes.count <= Self.longestFile else {
      throw MonitorKeyProblem("the monitor key \(path) is larger than \(Self.longestFile) bytes")
    }
    guard bytes.allSatisfy({ $0 < 0x80 }) else {
      throw MonitorKeyProblem("the monitor key \(path) is not ASCII text")
    }
    var line = bytes[...]
    if line.last == 0x0A {
      line = line.dropLast()
    }
    if line.last == 0x0D {
      line = line.dropLast()
    }
    guard !line.isEmpty, !line.contains(where: Self.isSpace) else {
      throw MonitorKeyProblem("the monitor key \(path) must hold one line without spaces")
    }
    return String(decoding: line, as: UTF8.self)
  }

  /// The file's bytes, at most one more than the longest file read.
  private func contents(of descriptor: Int32) throws -> [UInt8] {
    var bytes: [UInt8] = []
    var chunk = [UInt8](repeating: 0, count: Self.longestFile + 1)
    while bytes.count <= Self.longestFile {
      let wanted = Self.longestFile + 1 - bytes.count
      let count = chunk.withUnsafeMutableBytes { buffer in
        read(descriptor, buffer.baseAddress, wanted)
      }
      if count == 0 {
        break
      }
      guard count > 0 else {
        let code = errno
        if code == EINTR {
          continue
        }
        throw MonitorKeyProblem("the monitor key \(path) cannot be read (\(Self.reason(code)))")
      }
      bytes.append(contentsOf: chunk[..<count])
    }
    return bytes
  }

  /// Whether `byte` is white space as the host's check counts it: tab, line feed, vertical tab,
  /// form feed, carriage return, the four separators U+001C to U+001F, and space.
  private static func isSpace(_ byte: UInt8) -> Bool {
    (0x09...0x0D).contains(byte) || (0x1C...0x20).contains(byte)
  }

  /// The system's text for the error `code`.
  private static func reason(_ code: Int32) -> String {
    String(cString: strerror(code))
  }
}

/// The value of the host's variable `name` in `environment`, read as the host reads its
/// variables: without the white space around it, and `nil` when unset or blank.
func hostSetting(_ name: String, in environment: [String: String]) -> String? {
  guard let value = environment[name] else { return nil }
  // White space as the host counts it: Unicode's, and the separators U+001C to U+001F.
  let isSpace = { (scalar: Unicode.Scalar) in
    scalar.properties.isWhitespace || (0x1C...0x1F).contains(scalar.value)
  }
  let scalars = value.unicodeScalars
  guard let first = scalars.firstIndex(where: { !isSpace($0) }),
    let last = scalars.lastIndex(where: { !isSpace($0) })
  else {
    return nil
  }
  return String(scalars[first...last])
}
