import Foundation
import CryptoKit
import CommonCrypto

/// The phone's half of pc/link.py. Both must produce exactly the same values (tests/swift/main.swift).
enum AccountKeys {
    static func clean(_ email: String) -> String {
        email.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    }

    /// room: where the PC posts its address. key: what the phone proves it knows.
    static func derive(email: String, password: String) -> (room: String, key: String)? {
        let pw = Array(password.precomposedStringWithCanonicalMapping.utf8)
        let salt = Array("phonelink-v1:\(clean(email))".utf8)
        var master = [UInt8](repeating: 0, count: 32)
        let status = pw.withUnsafeBytes { p in
            CCKeyDerivationPBKDF(CCPBKDFAlgorithm(kCCPBKDF2), p.bindMemory(to: CChar.self).baseAddress, pw.count,
                                 salt, salt.count, CCPseudoRandomAlgorithm(kCCPRFHmacAlgSHA256), 600_000,
                                 &master, 32)
        }
        guard status == kCCSuccess else { return nil }
        let k = SymmetricKey(data: master)
        func mac(_ s: String) -> String { hex(HMAC<SHA256>.authenticationCode(for: Data(s.utf8), using: k)) }
        return ("a" + String(mac("room").prefix(40)), mac("link"))
    }

    /// side is "phone" or "pc"
    static func proof(key: String, side: String, ts: String, nonce: String) -> String {
        var bytes = [UInt8]()
        var i = key.startIndex
        while i < key.endIndex {
            let j = key.index(i, offsetBy: 2)
            bytes.append(UInt8(key[i..<j], radix: 16) ?? 0)
            i = j
        }
        return hex(HMAC<SHA256>.authenticationCode(for: Data("\(side)|\(ts)|\(nonce)".utf8),
                                                    using: SymmetricKey(data: bytes)))
    }

    private static func hex<S: Sequence>(_ b: S) -> String where S.Element == UInt8 {
        b.map { String(format: "%02x", $0) }.joined()
    }
}
