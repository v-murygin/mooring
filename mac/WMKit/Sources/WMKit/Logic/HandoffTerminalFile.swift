import Foundation

/// Opens a file with Terminal: `NSWorkspace` in the app, a recorder in tests.
@MainActor
public protocol TerminalOpening {
    func open(_ file: URL)
}

/// The `.command` file Terminal opens to continue a handed-over session on this Mac. It holds
/// the path of `mooring` and the session number, nothing else.
public enum HandoffTerminalFile {
    public static let prefix = "wm-continue-"
    public static let maxAge: TimeInterval = 86_400

    public static func fileName(sessionID: Int) -> String {
        "\(prefix)\(sessionID).command"
    }

    public static func text(cli: URL, sessionID: Int) -> String {
        "#!/bin/zsh\nexec \(quoted(cli.path)) continue \(sessionID)\n"
    }

    /// Writes the file into `folder` with mode 0700, replacing an earlier one. A session number
    /// that is not a positive integer writes nothing and answers nil: the number reaches a shell line.
    public static func write(in folder: URL, cli: URL, sessionID: Int) throws -> URL? {
        guard sessionID > 0 else { return nil }
        let url = folder.appending(path: fileName(sessionID: sessionID))
        let manager = FileManager.default
        try? manager.removeItem(at: url)
        guard manager.createFile(
            atPath: url.path, contents: Data(text(cli: cli, sessionID: sessionID).utf8),
            attributes: [.posixPermissions: 0o700]
        ) else {
            throw CocoaError(.fileWriteUnknown, userInfo: [NSFilePathErrorKey: url.path])
        }
        return url
    }

    /// Removes old files, writes the one for `sessionID` and hands it to `terminal`. Answers why
    /// it could not, or nil.
    @MainActor
    public static func open(
        sessionID: Int, cli: URL, in folder: URL, with terminal: any TerminalOpening
    ) -> String? {
        let failure = "Open in Terminal failed"
        sweep(in: folder, now: Date())
        do {
            guard let url = try write(in: folder, cli: cli, sessionID: sessionID) else {
                return "\(failure): the command could not be written"
            }
            terminal.open(url)
            return nil
        } catch {
            return "\(failure): \(error.localizedDescription)"
        }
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
