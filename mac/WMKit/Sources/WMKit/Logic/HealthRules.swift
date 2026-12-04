import Foundation

/// An agent problem the owner is told about in a notification.
public enum HealthCondition: String, CaseIterable, Sendable {
    case agentDown = "agent_down"
    case fuse
    case coreUnreachable = "core_unreachable"
    case tokenRefused = "token_refused"
    case watchdogGaveUp = "watchdog_gave_up"
    case watchdogDown = "watchdog_down"

    /// Seconds the condition holds before it is told.
    public var hold: TimeInterval {
        switch self {
        case .agentDown: 120
        case .tokenRefused: 60
        case .watchdogDown: 180
        case .fuse, .coreUnreachable, .watchdogGaveUp: 0
        }
    }

    /// Its end is told with "The agent is back".
    public var tellsRecovery: Bool {
        switch self {
        case .agentDown, .fuse, .coreUnreachable, .tokenRefused: true
        case .watchdogGaveUp, .watchdogDown: false
        }
    }
}

/// What the notices say besides their fixed text.
public struct HealthFacts: Equatable, Sendable {
    public var machineName: String?
    public var serverHost: String?
    public var coreDetail: String?
    public var coreFailingSince: Date?
    public var fuseNote: String?

    public init(
        machineName: String? = nil,
        serverHost: String? = nil,
        coreDetail: String? = nil,
        coreFailingSince: Date? = nil,
        fuseNote: String? = nil
    ) {
        self.machineName = machineName
        self.serverHost = serverHost
        self.coreDetail = coreDetail
        self.coreFailingSince = coreFailingSince
        self.fuseNote = fuseNote
    }
}

/// The agent problems true at one moment, before any hold time or rate limit.
public enum HealthRules {
    /// `status.json` older than this while launchd runs the job: the agent hangs.
    public static let staleAgentSeconds: TimeInterval = 90
    public static let staleWatchdogSeconds: TimeInterval = 60
    public static let coreFailingSeconds: TimeInterval = 300

    /// `fileMissingSince` is since when `status.json` has been missing, while it is: a job that
    /// runs without writing one for longer than `staleAgentSeconds` is down too.
    public static func raw(
        wm: WmStatus?, agent: AgentStatus?, watchdog: WatchdogStatus?, now: Date,
        fileMissingSince: Date? = nil
    ) -> Set<HealthCondition> {
        var raw: Set<HealthCondition> = []
        // A watchdog that stopped writing says nothing current; watchdog_down tells that.
        let watchdogNow = watchdog.flatMap { now.timeIntervalSince($0.writtenAt) <= staleWatchdogSeconds ? $0 : nil }
        if wm?.fuse.tripped == true || watchdogNow?.agent.crashloop == true {
            raw.insert(.fuse)
        }
        if watchdogNow?.gaveUp == true {
            raw.insert(.watchdogGaveUp)
        }
        // The fuse and the watchdog's give-up already say the agent is down.
        if raw.isDisjoint(with: [.fuse, .watchdogGaveUp]), let job = wm?.jobs.agent,
           agentDown(job, agent: agent, missingSince: fileMissingSince, now: now)
        {
            raw.insert(.agentDown)
        }
        // A file the agent stopped writing tells nothing about the server.
        if let agent, now.timeIntervalSince(agent.writtenAt) <= staleAgentSeconds {
            if agent.core.isRefused {
                raw.insert(.tokenRefused)
            } else if let since = agent.core.failingSince, now.timeIntervalSince(since) >= coreFailingSeconds {
                raw.insert(.coreUnreachable)
            }
        }
        if let job = wm?.jobs.watchdog, watchdogDown(job, watchdog: watchdog, now: now) {
            raw.insert(.watchdogDown)
        }
        return raw
    }

    /// A job the owner disabled is never down, and neither is one launchd did not describe;
    /// the same holds for the watchdog's job.
    private static func agentDown(
        _ job: JobState, agent: AgentStatus?, missingSince: Date?, now: Date
    ) -> Bool {
        guard job.enabled == true else { return false }
        if job.loaded == false || (job.loaded == true && job.running == false) {
            return true
        }
        guard job.running == true else { return false }
        guard let agent else {
            return missingSince.map { now.timeIntervalSince($0) > staleAgentSeconds } ?? false
        }
        return now.timeIntervalSince(agent.writtenAt) > staleAgentSeconds
    }

    private static func watchdogDown(_ job: JobState, watchdog: WatchdogStatus?, now: Date) -> Bool {
        guard job.plist, job.enabled == true else { return false }
        if job.running == false {
            return true
        }
        guard job.running == true, let watchdog else { return false }
        return now.timeIntervalSince(watchdog.writtenAt) > staleWatchdogSeconds
    }

    public static func facts(wm: WmStatus?, agent: AgentStatus?) -> HealthFacts {
        let server = agent?.server ?? wm?.server
        return HealthFacts(
            machineName: agent?.machineName,
            serverHost: server.flatMap(URL.init(string:))?.host(),
            coreDetail: agent?.core.detail ?? agent?.core.reason,
            coreFailingSince: agent?.core.failingSince,
            fuseNote: wm?.fuse.note
        )
    }
}
