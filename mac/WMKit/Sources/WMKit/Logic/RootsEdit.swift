import Foundation

/// The folders the panel can use, edited as the list `wm config set roots` takes.
public enum RootsEdit {
    /// `folders` appended in their order, as absolute paths; one already listed is skipped,
    /// also when the list spells it with `~`.
    public static func adding(_ folders: [URL], to roots: [String]) -> [String] {
        var result = roots
        var seen = Set(roots.map(absolute))
        for folder in folders {
            let path = absolute(folder.path)
            if seen.insert(path).inserted {
                result.append(path)
            }
        }
        return result
    }

    public static func removing(_ root: String, from roots: [String]) -> [String] {
        roots.filter { $0 != root }
    }

    private static func absolute(_ path: String) -> String {
        URL(fileURLWithPath: (path as NSString).expandingTildeInPath).standardizedFileURL.path
    }
}
