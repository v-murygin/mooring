import Foundation

/// Codex's account folders, edited as the list `wm config set codex_homes` takes. The first home
/// is the account a session without one uses.
public enum CodexHomesEdit {
    /// `homes` with `folder` appended as an absolute path; nil for a relative path, a folder
    /// already listed (also when the list spells it with `~` or reaches it through a symlink) or one
    /// that is not an existing folder. The path stored is the one picked, not the resolved one.
    public static func add(_ folder: URL, to homes: [String]) -> [String]? {
        guard folder.isFileURL, folder.relativePath.hasPrefix("/") else { return nil }
        let path = absolute(folder.path)
        var isFolder: ObjCBool = false
        guard FileManager.default.fileExists(atPath: path, isDirectory: &isFolder), isFolder.boolValue,
              !homes.map(resolved).contains(resolved(path))
        else { return nil }
        return homes + [path]
    }

    /// `homes` without the one at `index`; unchanged for an index outside the list and for the
    /// last home: the agent needs at least one.
    public static func remove(at index: Int, from homes: [String]) -> [String] {
        guard homes.count > 1, homes.indices.contains(index) else { return homes }
        var result = homes
        result.remove(at: index)
        return result
    }

    /// `homes` with the one at `index` first; unchanged for an index outside the list.
    public static func moveToTop(at index: Int, in homes: [String]) -> [String] {
        guard homes.indices.contains(index) else { return homes }
        var result = homes
        result.insert(result.remove(at: index), at: 0)
        return result
    }

    /// The question Remove asks first. `status.json` does not say which home a session runs on,
    /// so it names the live sessions of the whole Mac; a session keeps the folder it started with.
    public static func removeConfirm(home: String, liveSessions: Int) -> CodexHomeRemoval {
        let sessions = switch liveSessions {
        case ..<1: ""
        case 1: "1 session is live on this Mac; if it runs on this folder, it keeps running until it ends. "
        default: "\(liveSessions) sessions are live on this Mac; any on this folder keep running until they end. "
        }
        return CodexHomeRemoval(
            title: "Remove the Codex folder \(home)?",
            message: sessions + "New Codex sessions stop using it. The folder and its sign-in stay on disk.",
            button: "Remove"
        )
    }

    private static func resolved(_ path: String) -> String {
        URL(fileURLWithPath: absolute(path)).resolvingSymlinksInPath().path
    }

    private static func absolute(_ path: String) -> String {
        URL(fileURLWithPath: (path as NSString).expandingTildeInPath).standardizedFileURL.path
    }
}

/// Remove's question for one Codex folder.
public struct CodexHomeRemoval: Equatable, Sendable {
    public let title: String
    public let message: String
    public let button: String
}
