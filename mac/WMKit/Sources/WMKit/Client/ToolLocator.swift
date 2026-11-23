import Foundation

/// Finds a command-line tool where launchd finds it. A GUI app inherits only
/// `/usr/bin:/bin:/usr/sbin:/sbin`, so the app searches the agent's own PATH list instead.
public enum ToolLocator {
    /// The directories of the PATH the agent's LaunchAgents run with, in order.
    public static func directories(home: URL) -> [String] {
        let home = home.standardizedFileURL.path
        return [
            home + "/.local/bin", "/opt/homebrew/bin", "/usr/local/bin",
            "/usr/bin", "/bin", "/usr/sbin", "/sbin",
        ]
    }

    /// The first name in each directory in order; only then the next name in the same directories.
    public static func locate(names: [String], home: URL, isExecutable: (URL) -> Bool) -> URL? {
        let directories = directories(home: home)
        return names.lazy
            .flatMap { name in
                directories.lazy.map { URL(fileURLWithPath: $0, isDirectory: true).appending(path: name) }
            }
            .first(where: isExecutable)
    }

    /// The locator with the real file system.
    public static func locate(names: [String], home: URL) -> URL? {
        locate(names: names, home: home, isExecutable: isExecutableFile)
    }

    /// An executable file; a folder has execute bits too, but nothing can run it.
    public static func isExecutableFile(_ url: URL) -> Bool {
        var isDirectory: ObjCBool = false
        return FileManager.default.fileExists(atPath: url.path, isDirectory: &isDirectory)
            && !isDirectory.boolValue
            && FileManager.default.isExecutableFile(atPath: url.path)
    }
}
