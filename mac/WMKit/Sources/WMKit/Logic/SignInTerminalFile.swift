import Foundation

/// The `.command` file Terminal opens to sign an agent's account in. It holds the path of
/// `mooring`, an agent name the agent's status lists and the account number, nothing else.
public enum SignInTerminalFile {
    public static let prefix = "wm-signin-"
    public static let maxAge: TimeInterval = 86_400

    public static func fileName(agent: String, id: Int) -> String {
        "\(prefix)\(agent)-\(id).command"
    }

    public static func text(cli: URL, agent: String, id: Int) -> String {
        "#!/bin/zsh\nexec \(quoted(cli.path)) accounts signin \(agent) \(id)\n"
    }

    /// Writes the file into `folder` with mode 0700, replacing an earlier one. An agent outside
    /// `knownAgents` or not of the shape `^[a-z][a-z0-9-]{0,31}$`, or an id that is not
    /// positive, writes nothing and answers nil: both reach a shell line.
    public static func write(
        in folder: URL, cli: URL, agent: String, id: Int, knownAgents: [String]
    ) throws -> URL? {
        guard isAgentName(agent), knownAgents.contains(agent), id > 0 else { return nil }
        let url = folder.appending(path: fileName(agent: agent, id: id))
        let manager = FileManager.default
        try? manager.removeItem(at: url)
        guard manager.createFile(
            atPath: url.path, contents: Data(text(cli: cli, agent: agent, id: id).utf8),
            attributes: [.posixPermissions: 0o700]
        ) else {
            throw CocoaError(.fileWriteUnknown, userInfo: [NSFilePathErrorKey: url.path])
        }
        return url
    }

    /// Sweeps old files, writes this one and hands it to `terminal`. Answers why it could not, or nil.
    @MainActor
    public static func open(
        agent: String, id: Int, cli: URL, knownAgents: [String], in folder: URL, with terminal: any TerminalOpening
    ) -> String? {
        let failure = "Sign In failed"
        sweep(in: folder, now: Date())
        do {
            guard let url = try write(in: folder, cli: cli, agent: agent, id: id, knownAgents: knownAgents) else {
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

    private static func isAgentName(_ text: String) -> Bool {
        let bytes = Array(text.utf8)
        guard let first = bytes.first, (97...122).contains(first), bytes.count <= 32 else { return false }
        return bytes.allSatisfy { (97...122).contains($0) || (48...57).contains($0) || $0 == 45 }
    }

    /// Single quotes for zsh, with each quote inside written as '\''.
    private static func quoted(_ text: String) -> String {
        "'" + text.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }
}
