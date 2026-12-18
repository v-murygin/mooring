import Foundation

/// Whether the agent's job runs, as the Run the agent switch shows it.
public enum AgentRunState: Equatable, Sendable {
    case on
    case off
    /// launchctl did not say in time.
    case unknown
}

/// How the Agent tab offers Start and Stop.
public enum AgentRunControls: Equatable, Sendable {
    /// The switch, bound to the job's state.
    case toggle(AgentRunState)
    /// Plain Start and Stop buttons: the agent writes a contract this app cannot read, so its
    /// state is unknown, but `wm ctl` still takes them.
    case startStop
}

/// The question the app asks before it stops or restarts the agent.
public struct AgentConfirm: Equatable, Hashable, Identifiable, Sendable {
    public let title: String
    public let message: String
    public let button: String
    public let action: CtlAction

    public var id: String { title }
}

/// What the owner's click does: the `wm ctl` at once, or a question first.
public enum AgentStep: Equatable, Sendable {
    case run(CtlAction)
    case confirm(AgentConfirm)
}

/// The button offered with a failed `wm ctl`.
public enum AgentFollowUp: Equatable, Sendable {
    case start
    /// The same action again; launchd did not answer, so nothing is known to be stopped.
    case tryAgain(CtlAction)
    case openLoginItems
}

/// The update to the app's version, through `wm ctl update`.
public struct AgentUpdate: Equatable, Sendable {
    public let target: SemVer

    public init(target: SemVer) {
        self.target = target
    }

    public var title: String {
        "Update Agent to \(target.tag)"
    }
}

public struct AgentVersionActions: Equatable, Sendable {
    /// The version on disk the running agent restarts into.
    public let restartToRun: SemVer?
    public let update: AgentUpdate?

    public var restartToRunTitle: String? {
        restartToRun.map { "Restart to Run \($0)" }
    }
}

/// The Agent tab's rules: which state the run switch shows and what each button runs.
public enum AgentActions {
    public static let stop = AgentConfirm(
        title: "Stop the agent?",
        message: "Sessions keep running in tmux, but the panel and Telegram lose them until you start it "
            + "again here, in the panel or in Telegram.",
        button: "Stop",
        action: .stop
    )

    public static let restartConfirm = AgentConfirm(
        title: "Restart the agent?",
        message: "Sessions keep running; the panel reconnects in a few seconds.",
        button: "Restart",
        action: .restart
    )

    public static let rootsRestartNote = "Restart the agent to use the new folders"
    public static let watchdogMissing =
        "Without the watchdog, the panel cannot start, restart or update this Mac's agent."

    /// On while the job is enabled and loaded. A job the owner disabled is off whatever else
    /// launchd says; a fact launchd did not give leaves it unknown, never off.
    public static func runState(_ job: JobState?) -> AgentRunState {
        guard let job else { return .unknown }
        return runState(enabled: job.enabled, loaded: job.loaded)
    }

    /// The job as `wm status` reports it, else as the watchdog last saw it, the order the menu
    /// state reads them in. A watchdog file older than its stale limit counts as no reading, so
    /// no Start, Stop or Restart comes from an old file. Unknown when neither has launchd's answer.
    public static func runState(wm: WmStatus?, watchdog: WatchdogStatus?, now: Date) -> AgentRunState {
        let fromWm = runState(wm?.jobs.agent)
        guard fromWm == .unknown, let watchdog,
              now.timeIntervalSince(watchdog.writtenAt) <= HealthRules.staleWatchdogSeconds
        else { return fromWm }
        return runState(enabled: watchdog.agent.enabled, loaded: watchdog.agent.loaded)
    }

    /// The same rule for launchd's facts from any reading, also the watchdog's.
    public static func runState(enabled: Bool?, loaded: Bool?) -> AgentRunState {
        if enabled == false { return .off }
        guard let enabled, let loaded else { return .unknown }
        return enabled && loaded ? .on : .off
    }

    public static func runControls(availability: WmAvailability, run: AgentRunState) -> AgentRunControls {
        availability == .newerContract ? .startStop : .toggle(run)
    }

    /// An install rewrites the hooks and the LaunchAgents, so `wm doctor` runs again after it.
    /// A refused run changed nothing.
    public static func rerunsDoctor(after command: WmCommand, result: RunResult?) -> Bool {
        guard result?.refused == false else { return false }
        switch command {
        case .install: return true
        default: return false
        }
    }

    /// Turning the agent on starts it; turning it off asks first.
    public static func setRunning(_ on: Bool) -> AgentStep {
        on ? .run(.start) : .confirm(stop)
    }

    /// A restart asks first while a session runs.
    public static func restart(agent: AgentStatus?) -> AgentStep {
        (agent?.sessionsLive ?? 0) > 0 ? .confirm(restartConfirm) : .run(.restart)
    }

    /// `wm install --watchdog` while the watchdog's plist is missing.
    public static func installWatchdog(_ wm: WmStatus?) -> WmCommand? {
        wm?.jobs.watchdog.plist == false ? .install(watchdog: true) : nil
    }

    /// Repair reinstalls the watchdog only where it is installed.
    public static func repair(_ wm: WmStatus?) -> WmCommand {
        .install(watchdog: wm?.jobs.watchdog.plist ?? false)
    }

    /// The agent runs other folders than the ones set: the roots just set differ from the
    /// ones it started with, or `wm status` needs a restart while the versions match.
    public static func rootsNeedRestart(wm: WmStatus?, agent: AgentStatus?, lastSet: ConfigSetAnswer?) -> Bool {
        if let lastSet, lastSet.key == "roots", lastSet.applies == .known(.restart),
           case .list(let roots) = lastSet.value, let agent, roots != agent.roots {
            return true
        }
        guard let wm, wm.restartNeeded, let agent else { return false }
        return agent.agentVersion == wm.wmVersion
    }

    public static func versionActions(
        app: SemVer, agent: AgentStatus?, wm: WmStatus?, availability: WmAvailability
    ) -> AgentVersionActions {
        let running = agent.flatMap { SemVer($0.agentVersion) }
        let onDisk = wm.flatMap { SemVer($0.wmVersion) }
        var restartToRun: SemVer?
        if wm?.restartNeeded == true, let running, let onDisk, running != onDisk {
            restartToRun = onDisk
        }
        var update: AgentUpdate?
        if case .agentOlder(let target, preContract: false) = VersionCheck.verdict(
            app: app, running: running, onDisk: onDisk, availability: availability
        ), onDisk.map({ $0 < target }) ?? true {
            update = AgentUpdate(target: target)
        }
        return AgentVersionActions(restartToRun: restartToRun, update: update)
    }

    public static func followUp(_ failure: WmFailure, after action: CtlAction) -> AgentFollowUp? {
        switch failure.code {
        case "not_loaded": .start
        case "launchd_unanswered": .tryAgain(action)
        case "background_disabled": .openLoginItems
        default: nil
        }
    }

    /// What the Agent tab says for a failed `wm ctl`: an agent from before the app read the Login
    /// Items switch itself words the block its own way.
    public static func failureText(_ failure: WmFailure) -> String {
        failure.code == "background_disabled" ? LoginItemsText.blocked : failure.message
    }

    /// "pid 4321 (through Mooring's launcher, pid 4320)" while the agent's file names the launcher
    /// launchd runs, else launchd's pid alone.
    public static func pidText(launchd pid: Int?, agent: AgentStatus?) -> String? {
        guard let pid else { return nil }
        if let agent, let launcher = agent.launcherPID, launcher == pid, agent.pid != launcher {
            return "pid \(agent.pid) (through Mooring's launcher, pid \(launcher))"
        }
        return "pid \(pid)"
    }

    /// The word for an action that went through.
    public static func done(_ action: CtlAction) -> String {
        switch action {
        case .start: "Started"
        case .stop: "Stopped"
        case .restart: "Restarted"
        case .update: "Updated"
        }
    }
}
