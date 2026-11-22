import Foundation

/// The `.command` file Terminal opens to attach to a session on the agent's tmux socket.
public enum AttachScript {
    public struct Refusal: Error, Equatable {
        public let sessionID: Int
    }

    public static let prefix = "wm-attach-cs-"
    public static let maxAge: TimeInterval = 86_400

    public static func fileName(sessionID: Int) -> String {
        "\(prefix)\(sessionID).command"
    }

    public static func text(tmux: String, sessionID: Int) -> String {
        "#!/bin/zsh\nexec \(quoted(tmux)) -L wm attach -t cs-\(sessionID)\n"
    }

    /// Writes the file into `folder` with mode 0700, replacing an earlier one.
    public static func write(in folder: URL, tmux: String, sessionID: Int) throws -> URL {
        guard sessionID >= 0 else { throw Refusal(sessionID: sessionID) }
        let url = folder.appending(path: fileName(sessionID: sessionID))
        let manager = FileManager.default
        try? manager.removeItem(at: url)
        guard manager.createFile(
            atPath: url.path, contents: Data(text(tmux: tmux, sessionID: sessionID).utf8),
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

    /// Single quotes for zsh, with each quote inside written as '\''.
    private static func quoted(_ text: String) -> String {
        "'" + text.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }
}
