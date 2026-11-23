import CryptoKit
import Foundation

/// The release's `.sha256` file: one line `<64 hex>  <file name>`, as `shasum -a 256` writes it.
/// It catches a broken download; trust comes from the signature checks.
public enum Sha256File {
    public static func parse(_ text: String) -> (hex: String, name: String)? {
        let line = text.hasSuffix("\n") ? String(text.dropLast()) : text
        guard let match = line.wholeMatch(of: /([0-9a-fA-F]{64})  ([^\/\s*][^\/\n]*)/) else { return nil }
        return (String(match.output.1).lowercased(), String(match.output.2))
    }

    /// The digest the file gives for `dmg`; nil when it names another file or does not parse.
    public static func expected(_ text: String, dmg: String) -> String? {
        guard let parsed = parse(text), parsed.name == dmg else { return nil }
        return parsed.hex
    }

    /// The SHA-256 of a file, read in chunks so a large download never sits in memory whole.
    public static func digest(of url: URL) throws -> String {
        let handle = try FileHandle(forReadingFrom: url)
        defer { try? handle.close() }
        var hasher = SHA256()
        while let chunk = try handle.read(upToCount: 1 << 20), !chunk.isEmpty {
            hasher.update(data: chunk)
        }
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }
}
