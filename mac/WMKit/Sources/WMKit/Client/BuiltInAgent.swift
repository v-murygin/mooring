import Foundation

/// The agent Mooring.app carries in `Contents/Resources/agent` (scripts/build_agent_bundle.sh).
/// `mooring install` run from it links `~/.local/bin/mooring` and `wm` to its `bin/mooring`.
public enum BuiltInAgent {
    /// Which agent this Mac runs, as the app finds it.
    public enum Use: Equatable, Sendable {
        /// This copy of the app carries no agent (an Intel build).
        case absent
        /// No `mooring` anywhere: the built-in one is used.
        case notInstalled
        /// `mooring` links into this app.
        case inUse
        /// Another install: uv's, or another copy of the app's.
        case other(URL)
    }

    public static func mooring(appBundle: URL) -> URL {
        appBundle.appending(path: "Contents/Resources/agent/bin/mooring")
    }

    public static func use(located: URL?, appBundle: URL, isExecutable: (URL) -> Bool) -> Use {
        let own = mooring(appBundle: appBundle)
        guard isExecutable(own) else { return .absent }
        guard let located else { return .notInstalled }
        let resolved = located.resolvingSymlinksInPath().standardizedFileURL.path
        return resolved == own.resolvingSymlinksInPath().standardizedFileURL.path ? .inUse : .other(located)
    }

    /// What the Agent tab says about another install, and the button that switches.
    public static let switchTitle = "Use Built-in Agent"
    public static func otherLine(_ located: URL, home: URL) -> String {
        let shown = located.path.replacingOccurrences(of: home.standardizedFileURL.path, with: "~")
        return "This Mac runs the agent at \(shown). Mooring carries its own: switch to it so the app "
            + "and the agent update together. Pairing, sessions and settings stay."
    }
}
