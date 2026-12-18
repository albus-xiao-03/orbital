import CryptoKit
import Foundation
import OrbitalMonitorCore

/// SHA-256 and HMAC-SHA256 from CryptoKit, for the core's request signing.
///
/// The core builds every canonical string, nonce, timestamp and header, and compares signatures
/// itself; this type supplies only the two primitives, so no hand-written cryptography is in the
/// app.
struct CryptoKitSigner: SigningPrimitives {
  /// The 32-byte SHA-256 digest of `data`.
  func sha256(_ data: Data) -> Data {
    Data(SHA256.hash(data: data))
  }

  /// The 32-byte HMAC-SHA256 of `message` under `key`.
  func hmacSHA256(key: Data, message: Data) -> Data {
    Data(HMAC<SHA256>.authenticationCode(for: message, using: SymmetricKey(data: key)))
  }
}
