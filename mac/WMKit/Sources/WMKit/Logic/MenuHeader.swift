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

    /// The header's second line: the state, and while online how long ago the last heartbeat
    /// landed, so the menu needs no separate server line.
    public static func subtitle(
        state: MenuState, agent: AgentStatus?, ctl: CtlAction?, now: Date, timeZone: TimeZone = .current,
        runState: AgentRunState
    ) -> String {
        let base = line(state: state, agent: agent, ctl: ctl, now: now, timeZone: timeZone, runState: runState)
        switch state {
        case .waiting, .active, .idle:
            guard ctl == nil, let core = agent?.core, core.failingSince == nil, let ok = core.lastOkAt
            else { return base }
            return base + " · " + Ages.ago(ok, now: now)
        default:
            return base
        }
    }

    /// "Panel reconnecting since 10:40", only while the link is not open: an open link is the normal case.
    public static func panelProblem(_ panel: PanelLink, now: Date, timeZone: TimeZone = .current) -> String? {
        guard !panel.open else { return nil }
        return "Panel reconnecting" + (panel.since.map { " " + Ages.since($0, now: now, timeZone: timeZone) } ?? "")
    }

    /// "Panel link: open", or "Panel link: reconnecting since 10:40".
    public static func panel(_ panel: PanelLink, now: Date, timeZone: TimeZone = .current) -> String {
        if panel.open { return "Panel link: open" }
        guard let since = panel.since else { return "Panel link: reconnecting" }
        return "Panel link: reconnecting " + Ages.since(since, now: now, timeZone: timeZone)
    }

    /// The Keep Awake item's subtitle: "On · 1 live session, on power", "Idle · no live session",
    /// "Failed: caffeinate not found" or "Off".
    public static func keepAwake(_ state: KeepAwakeState) -> String {
        if state.when.value == .off { return "Off" }
        let reason = state.reason ?? ""
        if state.active {
            return reason.isEmpty ? "On" : "On · \(reason)"
        }
        if let failure = reason.dropPrefix("failed: ") {
            return "Failed: \(failure)"
        }
        let why = reason.dropPrefix("off: ") ?? reason
        return why.isEmpty ? "Idle" : "Idle · \(why)"
    }

    private static func progress(_ ctl: CtlAction) -> String {
        switch ctl {
        case .start: "Starting agent…"
        case .stop: "Stopping agent…"
        case .restart: "Restarting agent…"
        case .update: "Updating agent…"
        }
    }

    private static func line(_ problem: MenuProblem) -> String {
        switch problem {
        case .wmMissing: "Agent not installed"
        case .agentTooOld: "Agent needs an update"
        case .appTooOld: "Tether needs an update"
        case .notPaired: "Not paired"
        case .crashLoop: "Agent stopped after crashes"
        case .agentNotRunning: "Agent not running"
        case .statusStale: "Agent not responding"
        case .statusMissing: "Agent not reporting"
        case .statusUnreadable: "Agent state unreadable"
        case .stuck: "Agent stuck, restarting"
        }
    }

    private static func offline(_ agent: AgentStatus, now: Date, timeZone: TimeZone) -> String {
        if agent.core.isRefused { return "Offline · token refused" }
        let host = URL(string: agent.server)?.host() ?? agent.server
        let since = agent.core.failingSince.map { " " + Ages.since($0, now: now, timeZone: timeZone) } ?? ""
        return "Offline · \(host) unreachable" + since
    }

    private static func online(live: Int, waiting: Int) -> String {
        guard live > 0 else { return "Online · no sessions" }
        let sessions = live == 1 ? "1 session" : "\(live) sessions"
        switch waiting {
        case 0: return "Online · \(sessions)"
        default: return "Online · \(sessions), \(waiting) waiting"
        }
    }
}

private extension String {
    func dropPrefix(_ prefix: String) -> String? {
        hasPrefix(prefix) ? String(dropFirst(prefix.count)) : nil
    }
}
