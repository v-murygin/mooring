/// What the menu bar icon and the menu header say about the agent.
public enum MenuState: Equatable, Sendable {
    case problem(MenuProblem)
    /// The owner stopped the agent.
    case stopped
    /// The agent runs but core does not answer, or refused its token.
    case disconnected
    /// Sessions waiting for the owner.
    case waiting(Int)
    /// Live sessions, none waiting.
    case active(Int)
    case idle

    public var accessibilityLabel: String {
        let name = AppIdentity.name
        switch self {
        case .problem: return "\(name): agent problem"
        case .stopped: return "\(name): agent stopped"
        case .disconnected: return "\(name): not connected to the server"
        case .waiting: return "\(name): a session waits for you"
        case .active(let count): return "\(name): \(count) \(count == 1 ? "session" : "sessions") running"
        case .idle: return "\(name): agent running"
        }
    }

    /// The glyph in the asset catalog.
    public var imageName: String {
        switch self {
        case .problem: "MenuBar/problem"
        case .stopped: "MenuBar/stopped"
        case .disconnected: "MenuBar/disconnected"
        case .waiting: "MenuBar/waiting"
        case .active: "MenuBar/active"
        case .idle: "MenuBar/idle"
        }
    }

    /// The glyph is drawn at reduced strength: the owner has to act, or the agent is off.
    public var appearsDisabled: Bool {
        switch self {
        case .problem, .stopped: true
        case .disconnected, .waiting, .active, .idle: false
        }
    }
}

/// Why the agent needs the owner, in the order the rule ranks them.
public enum MenuProblem: Equatable, Sendable, CaseIterable {
    case wmMissing
    /// An agent from before the JSON commands.
    case agentTooOld
    /// The agent writes a contract version this app does not read.
    case appTooOld
    case notPaired
    case crashLoop
    /// The job is enabled but has had no process for a minute.
    case agentNotRunning
    case statusStale
    case statusMissing
    case statusUnreadable
    case stuck
}
