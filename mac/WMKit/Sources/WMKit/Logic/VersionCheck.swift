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
            WmOutcome.preContract.problem
        case .agentOlder:
            [running, onDisk].compactMap { $0 }.min().map { "Agent \($0) is older than this app (\(app))" }
        case .appOlder(let agent):
            "This app (\(app)) is older than the agent (\(agent))"
        case .newerContract:
            VersionCheck.newerAgentMessage
        }
    }
}

extension VersionVerdict {
    /// The button that updates an older agent. An agent without the JSON commands has no
    /// `wm ctl update`, so it gets none.
    public var updateAgentTitle: String? {
        guard case .agentOlder(_, preContract: false) = self else { return nil }
        return "Update Agent"
    }
}

/// Local version comparison only; the app never asks the network.
public enum VersionCheck {
    public static let newerAgentMessage = "This agent is newer than the app - update the app"
    public static let releaseRepo = "v-murygin/mooring"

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
        refusal(command, availability: availability) == nil
    }

    /// Why this agent cannot take `command`, said instead of running it; nil when it can. An
    /// agent from before the JSON commands takes only `wm status`, which tells it apart.
    public static func refusal(_ command: WmCommand, availability: WmAvailability) -> String? {
        switch (availability, command) {
        case (.newerContract, .ctl(.start)), (.newerContract, .ctl(.stop)), (.newerContract, .ctl(.restart)),
             (.newerContract, .status):
            return nil
        case (.newerContract, _):
            return newerAgentMessage
        case (.preContract, .status):
            return nil
        case (.preContract, _):
            return WmOutcome.preContract.problem
        case (.unknown, _), (.missing, _), (.ready, _):
            return nil
        }
    }

    /// "App 0.6.0, agent 0.6.0 (running), mooring 0.6.0 (on disk)", with `cli` the name found.
    public static func aboutLine(
        app: SemVer, running: String?, onDisk: String?, availability: WmAvailability, cli: String
    ) -> String {
        // An agent before the JSON commands writes no status file: whether it runs is unknown.
        let agent = running.map { "Agent \($0)" }
            ?? (availability == .preContract ? "Agent version unknown" : "Agent not running")
        // The installed agent only when it is not the one running: then a restart picks it up.
        let wm: String? = switch (onDisk, availability) {
        case (let version?, _) where version == running: nil
        case (let version?, _): "\(cli) \(version) installed"
        case (nil, .missing): "\(cli) not found"
        case (nil, .preContract): "\(cli) older than \(ContractVersion.minAgent)"
        case (nil, _): nil
        }
        return (["Mooring \(app)", agent] + (wm.map { [$0] } ?? [])).joined(separator: " · ")
    }

    /// The Terminal lines that download, check and open the app's release (the latest one without
    /// a version). They download into a new empty folder, so a file from an earlier download is
    /// never checked or opened in its place.
    public static func appInstallLines(version: SemVer?) -> String {
        let tag = version.map { " " + $0.tag } ?? ""
        let name = version.map { "Mooring-\($0)" } ?? "Mooring-*"
        let download = "gh release download\(tag) -R \(releaseRepo) -p 'Mooring-*.dmg*'"
        return """
            d=$(mktemp -d) && \(download) -D "$d" \\
              && cd "$d" && shasum -a 256 -c \(name).dmg.sha256 && open \(name).dmg
            """
    }
}
