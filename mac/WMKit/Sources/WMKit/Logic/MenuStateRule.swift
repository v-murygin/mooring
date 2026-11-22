import Foundation

/// Everything the rule reads, so it stays a pure function of what the stores hold and the time.
public struct MenuStateInput: Sendable {
    public var availability: WmAvailability
    public var agentFile: AgentFileState
    public var agent: AgentStatus?
    public var watchdog: WatchdogStatus?
    public var wm: WmStatus?
    public var ctlRunning: CtlAction?
    public var lastOwnerAction: Date?
    /// Since when `status.json` has been missing, while it is.
    public var fileMissingSince: Date?
    /// This app's version, which the agent's is compared with.
    public var app: SemVer
    public var now: Date

    public init(
        availability: WmAvailability, agentFile: AgentFileState, agent: AgentStatus?,
        watchdog: WatchdogStatus?, wm: WmStatus?, ctlRunning: CtlAction?, lastOwnerAction: Date?,
        fileMissingSince: Date?, app: SemVer, now: Date
    ) {
        self.availability = availability
        self.agentFile = agentFile
        self.agent = agent
        self.watchdog = watchdog
        self.wm = wm
        self.ctlRunning = ctlRunning
        self.lastOwnerAction = lastOwnerAction
        self.fileMissingSince = fileMissingSince
        self.app = app
        self.now = now
    }
}

public enum MenuStateRule {
    /// A failing core is only shown after this long, so a slow beat is not an outage.
    public static let coreGraceSeconds: TimeInterval = 60
    /// A job without a process is only a problem after this long, and after an owner's action.
    public static let jobGraceSeconds: TimeInterval = 60

    public static func evaluate(_ input: MenuStateInput) -> MenuState {
        // While `wm ctl` runs, files and launchd disagree for a moment; no problem shows.
        if input.ctlRunning == nil, let problem = problem(input) {
            return .problem(problem)
        }
        let job = Job(input)
        if job.enabled == false || (job.enabled == nil && input.agentFile == .stopped) {
            return .stopped
        }
        // Only a file the running pid wrote says anything about sessions or core.
        guard input.agentFile == .fresh, let agent = input.agent else { return .idle }
        if agent.core.isRefused || coreFailedLong(agent.core, now: input.now) {
            return .disconnected
        }
        if agent.sessionsWaiting > 0 { return .waiting(agent.sessionsWaiting) }
        if agent.sessionsLive > 0 { return .active(agent.sessionsLive) }
        return .idle
    }

    private static func problem(_ input: MenuStateInput) -> MenuProblem? {
        if input.availability == .missing { return .wmMissing }
        switch VersionCheck.verdict(
            app: input.app, agent: input.agent, wm: input.wm, availability: input.availability
        ) {
        case .agentOlder: return .agentTooOld
        case .newerContract: return .appTooOld
        case .same, .appOlder: break
        }
        if input.agentFile == .newerContract { return .appTooOld }
        if input.wm?.paired == false { return .notPaired }
        let tripped = input.wm.map(\.fuse.tripped) ?? (input.watchdog?.agent.crashloop == true)
        if tripped { return .crashLoop }
        let job = Job(input)
        let ownerJustActed = input.lastOwnerAction.map {
            input.now.timeIntervalSince($0) <= jobGraceSeconds
        } ?? false
        if job.enabled == true, !job.running, job.silentSeconds > Int(jobGraceSeconds), !ownerJustActed {
            return .agentNotRunning
        }
        switch input.agentFile {
        case .stale: return .statusStale
        case .missing:
            let gone = input.fileMissingSince.map { input.now.timeIntervalSince($0) } ?? 0
            return ownerJustActed || gone <= TimeInterval(RefreshCadence.staleAfterSeconds)
                ? nil : .statusMissing
        case .unreadable: return .statusUnreadable
        case .unknown, .fresh, .stopped, .newerContract: break
        }
        if input.agentFile == .fresh, input.agent?.stuck.isEmpty == false { return .stuck }
        return nil
    }

    private static func coreFailedLong(_ core: CoreLink, now: Date) -> Bool {
        guard let since = core.failingSince else { return false }
        return now.timeIntervalSince(since) > coreGraceSeconds
    }

    /// The agent job as `wm status` reports it, else as the watchdog last saw it. A reading
    /// launchctl did not answer in time counts as no reading.
    private struct Job {
        let enabled: Bool?
        let running: Bool
        /// Seconds since the agent last signalled it was alive; huge when it never did.
        let silentSeconds: Int

        init(_ input: MenuStateInput) {
            if let job = input.wm?.jobs.agent,
               let known = Self.known(job.loaded, job.running, job.pid, job.enabled) {
                (enabled, running) = known
                silentSeconds = input.wm?.aliveAgeSeconds ?? .max
            } else if let probe = input.watchdog?.agent,
                      let known = Self.known(probe.loaded, probe.running, probe.pid, probe.enabled) {
                (enabled, running) = known
                // The alive file's age in `wm status` is newer than the watchdog's last pass.
                silentSeconds = input.wm.map { $0.aliveAgeSeconds ?? .max } ?? probe.aliveAgeSeconds ?? .max
            } else {
                enabled = nil
                running = false
                silentSeconds = .max
            }
        }

        /// (enabled, running), when launchd answered every part of it.
        private static func known(
            _ loaded: Bool?, _ running: Bool?, _ pid: Int?, _ enabled: Bool?
        ) -> (Bool?, Bool)? {
            guard let loaded, let running, let enabled else { return nil }
            return (enabled, loaded && running && pid != nil)
        }
    }
}
