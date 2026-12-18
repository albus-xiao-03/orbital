/// Byte counts for display, in binary units, by integer arithmetic and without a locale, so a
/// count reads the same on every machine.
public enum ByteFormatting {
  /// The units above a byte, each 1024 times the one before.
  static let units = ["KiB", "MiB", "GiB", "TiB", "PiB", "EiB"]

  /// `bytes` for display: `512 B`, `4.2 KiB`, `256 KiB`, `1.5 GiB`.
  ///
  /// A count below 1024 is shown exactly. A larger one is shown in the largest unit it fills:
  /// with one decimal below 10 of that unit, in whole units from 10. Both are cut toward zero, so
  /// the text never shows more than the count. A negative count has a leading `-`.
  public static func text(_ bytes: Int) -> String {
    let sign = bytes < 0 ? "-" : ""
    let count = UInt64(bytes.magnitude)
    guard count >= 1024 else { return "\(sign)\(count) B" }
    var index = 0
    var shift: UInt64 = 10
    while index + 1 < units.count, count >> (shift + 10) != 0 {
      index += 1
      shift += 10
    }
    let whole = count >> shift
    guard whole < 10 else { return "\(sign)\(whole) \(units[index])" }
    // The rest is below 2^60, so ten times it stays below 2^64.
    let rest = count & ((1 << shift) - 1)
    let tenth = (rest * 10) >> shift
    return "\(sign)\(whole).\(tenth) \(units[index])"
  }
}
