import Foundation

/// Finds the agent's CLI where launchd finds it. A GUI app inherits only
/// `/usr/bin:/bin:/usr/sbin:/sbin`, so the app builds the agent's own PATH list instead.
public enum WmLocator {
    /// The PATH the agent's LaunchAgents run with.
    public static func launchdPath(home: URL) -> String {
        directories(home: home).joined(separator: ":")
    }

    /// The file names looked for, in this order: an agent older than the `tether` name has only `wm`.
    public static let names = ["tether", "wm"]

    /// `tether` in `~/.local/bin`, then in each directory of the launchd PATH in order; only then
    /// `wm` in the same directories.
    public static func locate(home: URL, isExecutable: (URL) -> Bool) -> URL? {
        let directories = directories(home: home)
        return names.lazy
            .flatMap { name in
                directories.lazy.map { URL(fileURLWithPath: $0, isDirectory: true).appending(path: name) }
            }
            .first(where: isExecutable)
    }

    /// The name the app shows in commands and versions for the file it found.
    public static func cliName(for wm: URL?) -> String {
        wm?.lastPathComponent == "wm" ? "wm" : AppIdentity.cliName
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
