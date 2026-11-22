import Foundation

public enum ContractVersion {
    /// The `"v"` this app reads.
    public static let supported = 1
    /// The first agent that has the JSON commands and the state files.
    public static let minAgent = SemVer(0, 5, 0)

    /// The document's `"v"`, when it is a JSON object that has one.
    public static func of(_ data: Data) -> Int? {
        struct Versioned: Decodable { let v: Int? }
        return (try? JSONDecoder().decode(Versioned.self, from: data))?.v
    }
}
