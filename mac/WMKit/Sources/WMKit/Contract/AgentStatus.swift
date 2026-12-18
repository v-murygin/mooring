import Foundation

/// `status.json`: what the running agent knows about itself, written every few seconds.
public struct AgentStatus: Decodable, Sendable, Equatable {
    public let v: Int
    public let writtenAt: Date
    public let agentVersion: String
    public let pid: Int
    /// The launcher that started this agent; nil when launchd started wm itself.
    public let launcherPID: Int?
    public let startedAt: Date
    public let machineId: Int
    public let machineName: String?
    public let server: String
    /// Threads past their bound; the watchdog restarts an agent that has any.
    public let stuck: [String]
    public let core: CoreLink
    public let panel: PanelLink
    public let sessions: [SessionRow]
    public let sessionsLive: Int
    public let sessionsWaiting: Int
    /// Each agent the catalog knows: version, sign-in, models.
    public let agents: [AgentRow]
    /// Every agent's accounts, as the heartbeat sends them.
    public let accounts: [AccountEntry]
    /// The last cswap read that worked; nil when cswap is missing or never answered.
    public let cswap: AccountsSnapshot?
    public let cswapVersion: String?
    public let roots: [String]
    public let keepAwake: KeepAwakeState?
    private let storedHandoffs: [HandoffRow]?

    /// Sessions handed over to this Mac whose record `mooring continue` reads; none from an
    /// agent before handoffs.
    public var handoffs: [HandoffRow] { storedHandoffs ?? [] }

    private enum CodingKeys: String, CodingKey {
        case v, writtenAt, agentVersion, pid, startedAt, machineId, machineName, server, stuck, core
        case panel, sessions, sessionsLive, sessionsWaiting, agents, accounts, cswap, cswapVersion, roots
        case keepAwake
        case launcherPID = "launcherPid"
        case storedHandoffs = "handoffs"
    }
}

/// One handoff record: the session number and when the agent wrote it. No folder or id.
public struct HandoffRow: Decodable, Sendable, Equatable {
    public let sessionId: Int
    public let at: Date
}

/// The heartbeat to core.
public struct CoreLink: Decodable, Sendable, Equatable {
    public let lastOkAt: Date?
    /// The first failed beat of the current failure run; nil while the beats answer.
    public let failingSince: Date?
    /// `unreachable`, `refused` (the token) or `http_<status>`.
    public let reason: String?
    public let detail: String?

    public var isRefused: Bool { reason == "refused" }
}

/// The websocket to the panel.
public struct PanelLink: Decodable, Sendable, Equatable {
    public let open: Bool
    public let since: Date?
    /// The exception's class name only.
    public let lastError: String?
}

/// One pane on the agent's tmux socket. No title, folder or prompt.
public struct SessionRow: Decodable, Sendable, Equatable {
    public let id: Int
    public let generation: Int
    public let alive: Bool
    public let waiting: Bool
    public let createdAt: Date?
}

/// One agent of the catalog. No path, no model names.
public struct AgentRow: Decodable, Sendable, Equatable {
    public let agent: String
    public let version: String?
    public let signedIn: Bool
    /// How many models the agent offers.
    public let models: Int
    public let minVersion: String?
    public let belowMin: Bool
}

/// One account of one agent: a cswap account of Claude's, a Codex home. A label is the most it
/// carries.
public struct AccountEntry: Decodable, Sendable, Equatable {
    public let agent: String
    /// cswap's number for Claude, the place in `codex_homes` for Codex; from 1.
    public let id: Int
    public let label: String?
    public let active: Bool
    public let signedIn: Bool
    /// Nil also for usage this app cannot read: one bad row does not sink the whole status.
    public let usage: Account.Usage?

    private enum CodingKeys: String, CodingKey {
        case agent, id, label, active, signedIn, usage
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        agent = try container.decode(String.self, forKey: .agent)
        id = try container.decode(Int.self, forKey: .id)
        label = try container.decodeIfPresent(String.self, forKey: .label)
        active = try container.decode(Bool.self, forKey: .active)
        signedIn = try container.decode(Bool.self, forKey: .signedIn)
        usage = (try? container.decodeIfPresent(Account.Usage.self, forKey: .usage)) ?? nil
    }
}

public struct AccountsSnapshot: Decodable, Sendable, Equatable {
    public let readAt: Date?
    public let active: Int?
    public let autoRunning: Bool
    public let accounts: [Account]
}

public struct Account: Decodable, Sendable, Equatable {
    public let number: Int?
    public let email: String?
    public let alias: String?
    public let active: Bool
    public let usage: Usage?
    public let loginExpiresAt: Date?

    public struct Usage: Decodable, Sendable, Equatable {
        public let fiveHour: UsageWindow?
        public let sevenDay: UsageWindow?
    }
}

public struct UsageWindow: Decodable, Sendable, Equatable {
    /// Percent used.
    public let pct: Double?
    public let resetsAt: Date?

    public init(pct: Double?, resetsAt: Date?) {
        self.pct = pct
        self.resetsAt = resetsAt
    }
}

public enum KeepAwakeWhen: String, Sendable, CaseIterable {
    case off
    case sessions
    case always
}

public enum KeepAwakePower: String, Sendable, CaseIterable {
    case ac
    case any
}

public enum KeepAwakeDisplay: String, Sendable, CaseIterable {
    case allow
    case on
}

/// The keep-awake setting and what the agent does about it now.
public struct KeepAwakeState: Decodable, Sendable, Equatable {
    public let when: ContractEnum<KeepAwakeWhen>
    public let power: ContractEnum<KeepAwakePower>
    public let display: ContractEnum<KeepAwakeDisplay>
    public let active: Bool
    public let since: Date?
    /// caffeinate's pid while it runs.
    public let pid: Int?
    public let reason: String?
    /// Remote access; nil from an agent before it.
    public let remote: RemoteAccessState?
}

/// `keep_awake.remote`: what remote access does now.
public struct RemoteAccessState: Decodable, Sendable, Equatable {
    public let mode: ContractEnum<KeepAwakeWhen>
    public let batteryFloor: Int
    public let state: ContractEnum<RemoteAccessPhase>
}

public enum RemoteAccessPhase: String, Sendable, CaseIterable {
    case off
    case on
    case waiting
    case pausedBattery = "paused_battery"
    case pausedHot = "paused_hot"
    case needsPermission = "needs_permission"
}

/// The battery percent under which remote access lets the Mac sleep again.
public enum RemoteBatteryFloor: String, Sendable, CaseIterable {
    case ten = "10"
    case twenty = "20"
    case thirty = "30"
    case forty = "40"
    case fifty = "50"
}
