import Foundation

/// The frozen clock of a fixture scenario: `<scenario>/clock` beside `state/` holds one UTC
/// time, so the scenario's state files are as old as when it was written.
public enum FixtureClock {
    public static func read(stateDir: URL) -> Date? {
        let file = stateDir.standardizedFileURL.deletingLastPathComponent().appending(path: "clock")
        guard let text = try? String(contentsOf: file, encoding: .utf8) else { return nil }
        return try? Date(text.trimmingCharacters(in: .whitespacesAndNewlines), strategy: .iso8601)
    }
}
