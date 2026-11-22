/// How the app's version compares with the agent's.
public enum VersionVerdict: Equatable, Sendable {
    case same
    /// The agent is older than the app; `preContract` is an agent without the JSON commands.
    case agentOlder(target: SemVer, preContract: Bool)
    /// The agent is newer than the app.
    case appOlder(agent: SemVer)
    /// The agent writes a contract version above the one this app reads.
    case newerContract

    /// The line the app shows for it; nil when there is nothing to say.
    public func message(app: SemVer, running: SemVer?, onDisk: SemVer?) -> String? {
        switch self {
        case .same:
            nil
        case .agentOlder(_, preContract: true):
            "The agent is older than this app (\(app))"
        case .agentOlder:
            [running, onDisk].compactMap { $0 }.min().map { "Agent \($0) is older than this app (\(app))" }
        case .appOlder(let agent):
            "This app (\(app)) is older than the agent (\(agent))"
        case .newerContract:
            VersionCheck.newerAgentMessage
        }
    }
}

/// Local version comparison only; the app never asks the network.
public enum VersionCheck {
    public static let newerAgentMessage = "This agent is newer than the app - update the app"
    public static let releaseRepo = "v-murygin/workflow-murygin"

    /// `running` is the agent that writes `status.json`, `onDisk` the wm that answers `wm status`.
    public static func verdict(
        app: SemVer, running: SemVer?, onDisk: SemVer?, availability: WmAvailability
    ) -> VersionVerdict {
        switch availability {
        case .newerContract:
            return .newerContract
        case .preContract:
            return .agentOlder(target: app, preContract: true)
        case .unknown, .missing, .ready:
            break
        }
        let known = [running, onDisk].compactMap { $0 }
        if let newest = known.max(), newest > app {
            return .appOlder(agent: newest)
        }
        if known.contains(where: { $0 < app }) {
            return .agentOlder(target: app, preContract: false)
        }
        return .same
    }

    /// The verdict for the agent that writes `status` and the wm that answered `wm`.
    public static func verdict(
        app: SemVer, agent: AgentStatus?, wm: WmStatus?, availability: WmAvailability
    ) -> VersionVerdict {
        verdict(
            app: app,
            running: agent.flatMap { SemVer($0.agentVersion) },
            onDisk: wm.flatMap { SemVer($0.wmVersion) },
            availability: availability
        )
    }

    /// An agent newer than the contract this app reads still takes Start, Stop and Restart:
    /// `wm ctl` stays stable. Everything else waits for an app update.
    public static func allows(_ command: WmCommand, availability: WmAvailability) -> Bool {
        guard availability == .newerContract else { return true }
        switch command {
        case .ctl(.start), .ctl(.stop), .ctl(.restart): return true
        default: return false
        }
    }

    /// "App 0.5.0, agent 0.5.0 (running), wm 0.5.0 (on disk)".
    public static func aboutLine(
        app: SemVer, running: String?, onDisk: String?, availability: WmAvailability
    ) -> String {
        // An agent before the JSON commands writes no status file: whether it runs is unknown.
        let agent = running.map { "agent \($0) (running)" }
            ?? (availability == .preContract ? "agent version unknown" : "agent not running")
        let wm: String = switch (onDisk, availability) {
        case (let version?, _): "wm \(version) (on disk)"
        case (nil, .missing): "wm not found"
        case (nil, .preContract): "wm older than \(ContractVersion.minAgent)"
        case (nil, _): "wm not read yet"
        }
        return "App \(app), \(agent), \(wm)"
    }

    /// The Terminal lines that download, check and open the app's release (the latest one without
    /// a version). They download into a new empty folder, so a file from an earlier download is
    /// never checked or opened in its place.
    public static func appInstallLines(version: SemVer?) -> String {
        let tag = version.map { " " + $0.tag } ?? ""
        let name = version.map { "WorkflowMurygin-\($0)" } ?? "WorkflowMurygin-*"
        let download = "gh release download\(tag) -R \(releaseRepo) -p 'WorkflowMurygin-*.dmg*'"
        return """
            d=$(mktemp -d) && \(download) -D "$d" \\
              && cd "$d" && shasum -a 256 -c \(name).dmg.sha256 && open \(name).dmg
            """
    }
}
