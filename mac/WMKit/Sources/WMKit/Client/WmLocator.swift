import Foundation

/// Finds `wm` where launchd finds it. A GUI app inherits only `/usr/bin:/bin:/usr/sbin:/sbin`,
/// so the app builds the agent's own PATH list instead.
public enum WmLocator {
    /// The PATH the agent's LaunchAgents run with.
    public static func launchdPath(home: URL) -> String {
        directories(home: home).joined(separator: ":")
    }

    /// `~/.local/bin/wm` first, then each directory of the launchd PATH in order.
    public static func locate(home: URL, isExecutable: (URL) -> Bool) -> URL? {
        directories(home: home)
            .map { URL(fileURLWithPath: $0, isDirectory: true).appending(path: "wm") }
            .first(where: isExecutable)
    }

    /// The locator with the real file system.
    public static func locate(home: URL) -> URL? {
        locate(home: home) { FileManager.default.isExecutableFile(atPath: $0.path) }
    }

    private static func directories(home: URL) -> [String] {
        let home = home.standardizedFileURL.path
        return [
            home + "/.local/bin", "/opt/homebrew/bin", "/usr/local/bin",
            "/usr/bin", "/bin", "/usr/sbin", "/sbin",
        ]
    }
}
