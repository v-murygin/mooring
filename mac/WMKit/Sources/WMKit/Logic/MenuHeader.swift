import Foundation

/// The menu's informational lines: the machine, its state, the server, the panel link and
/// keep-awake.
public enum MenuHeader {
    public static func title(agent: AgentStatus?) -> String {
        agent?.machineName ?? "This Mac"
    }

    /// One line for the agent's state. A `wm ctl` on its way says what it does instead. While
    /// launchd's answer is unknown, a stopped or not-running agent is only as known as that answer.
    public static func line(
        state: MenuState, agent: AgentStatus?, ctl: CtlAction?, now: Date, timeZone: TimeZone = .current,
        runState: AgentRunState
    ) -> String {
        if let ctl {
            return progress(ctl)
        }
        switch state {
        case .problem(.agentNotRunning) where runState == .unknown, .stopped where runState == .unknown:
            return "Agent state unknown"
        case .problem(let problem):
            return line(problem)
        case .stopped:
            return "Agent stopped"
        case .disconnected:
            guard let agent else { return "Offline" }
            return offline(agent, now: now, timeZone: timeZone)
        case .waiting, .active, .idle:
            guard let agent else { return "Waiting for the agent" }
            return online(live: agent.sessionsLive, waiting: agent.sessionsWaiting)
        }
    }

    /// "Server: last heartbeat 7 s ago", or the failure and since when.
    public static func server(_ core: CoreLink, now: Date, timeZone: TimeZone = .current) -> String {
        if let since = core.failingSince {
            return "Server: \(reason(core.reason)) " + Ages.since(since, now: now, timeZone: timeZone)
        }
        guard let ok = core.lastOkAt else { return "Server: no heartbeat yet" }
        return "Server: last heartbeat " + Ages.ago(ok, now: now)
    }

    /// "Panel link: open", or "Panel link: reconnecting since 10:40".
    public static func panel(_ panel: PanelLink, now: Date, timeZone: TimeZone = .current) -> String {
        if panel.open { return "Panel link: open" }
        guard let since = panel.since else { return "Panel link: reconnecting" }
        return "Panel link: reconnecting " + Ages.since(since, now: now, timeZone: timeZone)
    }

    public static func keepAwake(_ state: KeepAwakeState) -> String {
        if state.when.value == .off { return "Keep awake is off" }
        let reason = state.reason ?? ""
        if state.active {
            return reason.isEmpty ? "Keeping the Mac awake" : "Keeping the Mac awake - \(reason)"
        }
        if let failure = reason.dropPrefix("failed: ") {
            return "Keep awake failed: \(failure)"
        }
        let why = reason.dropPrefix("off: ") ?? reason
        return why.isEmpty ? "Not keeping awake" : "Not keeping awake - \(why)"
    }

    private static func progress(_ ctl: CtlAction) -> String {
        switch ctl {
        case .start: "Starting the agent…"
        case .stop: "Stopping the agent…"
        case .restart: "Restarting the agent…"
        case .update: "Updating the agent…"
        }
    }

    private static func line(_ problem: MenuProblem) -> String {
        switch problem {
        case .wmMissing: "Agent not installed"
        case .agentTooOld: "Agent needs an update"
        case .appTooOld: "This app needs an update"
        case .notPaired: "Not paired"
        case .crashLoop: "Agent stopped after repeated crashes"
        case .agentNotRunning: "Agent not running"
        case .statusStale: "Agent not responding"
        case .statusMissing: "Agent not reporting its state"
        case .statusUnreadable: "Agent state unreadable"
        case .stuck: "Agent stuck - the watchdog restarts it"
        }
    }

    private static func offline(_ agent: AgentStatus, now: Date, timeZone: TimeZone) -> String {
        if agent.core.isRefused { return "Offline: the server refused this Mac's token" }
        let host = URL(string: agent.server)?.host() ?? agent.server
        let since = agent.core.failingSince.map { " " + Ages.since($0, now: now, timeZone: timeZone) } ?? ""
        return "Offline: cannot reach \(host)" + since
    }

    private static func online(live: Int, waiting: Int) -> String {
        guard live > 0 else { return "Online - no sessions" }
        let sessions = live == 1 ? "1 session" : "\(live) sessions"
        switch waiting {
        case 0: return "Online - \(sessions)"
        case 1: return "Online - \(sessions), 1 waits for you"
        default: return "Online - \(sessions), \(waiting) wait for you"
        }
    }

    /// `unreachable`, `refused` or `http_<status>`, as words.
    private static func reason(_ reason: String?) -> String {
        switch reason {
        case "unreachable": return "unreachable"
        case "refused": return "refused the token"
        case let code? where code.hasPrefix("http_"): return "HTTP " + code.dropFirst(5)
        case let other?: return other
        case nil: return "failing"
        }
    }
}

private extension String {
    func dropPrefix(_ prefix: String) -> String? {
        hasPrefix(prefix) ? String(dropFirst(prefix.count)) : nil
    }
}
