import Foundation

/// The `.command` file Terminal opens to run a tool's catalog command by hand.
public enum ToolTerminalFile {
    public static let prefix = "wm-tool-"
    public static let maxAge: TimeInterval = 86_400

    public static func fileName(tool: String, action: String) -> String {
        "\(prefix)\(tool)-\(action).command"
    }

    public static func text(cli: URL, tool: String, action: String) -> String {
        "#!/bin/zsh\nexec \(quoted(cli.path)) tools run \(tool) \(action)\n"
    }

    /// Writes the file into `folder` with mode 0700, replacing an earlier one. An id that is not
    /// lowercase letters writes nothing and answers nil: the ids come from the agent's answer and
    /// reach a shell line.
    public static func write(in folder: URL, cli: URL, tool: String, action: String) throws -> URL? {
        guard isID(tool), isID(action) else { return nil }
        let url = folder.appending(path: fileName(tool: tool, action: action))
        let manager = FileManager.default
        try? manager.removeItem(at: url)
        guard manager.createFile(
            atPath: url.path, contents: Data(text(cli: cli, tool: tool, action: action).utf8),
            attributes: [.posixPermissions: 0o700]
        ) else {
            throw CocoaError(.fileWriteUnknown, userInfo: [NSFilePathErrorKey: url.path])
        }
        return url
    }

    /// Removes the files this app wrote that are older than a day.
    public static func sweep(in folder: URL, now: Date) {
        let manager = FileManager.default
        let names = (try? manager.contentsOfDirectory(atPath: folder.path)) ?? []
        for name in names where name.hasPrefix(prefix) && name.hasSuffix(".command") {
            let url = folder.appending(path: name)
            let modified = (try? manager.attributesOfItem(atPath: url.path))?[.modificationDate] as? Date
            if let modified, now.timeIntervalSince(modified) > maxAge {
                try? manager.removeItem(at: url)
            }
        }
    }

    private static func isID(_ text: String) -> Bool {
        !text.isEmpty && text.utf8.allSatisfy { $0 >= 97 && $0 <= 122 }
    }

    /// Single quotes for zsh, with each quote inside written as '\''.
    private static func quoted(_ text: String) -> String {
        "'" + text.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }
}
