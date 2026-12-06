import Foundation

/// The menu's session and account rows.
public enum MenuRows {
    public static let sessionLimit = 5

    /// Live sessions, newest first, up to the limit; `more` counts the live ones left out.
    public static func sessions(_ agent: AgentStatus) -> (shown: [SessionRow], more: Int) {
        let live = agent.sessions
            .filter(\.alive)
            .sorted { ($0.createdAt ?? .distantPast) > ($1.createdAt ?? .distantPast) }
        return (Array(live.prefix(sessionLimit)), max(0, live.count - sessionLimit))
    }

    public static func title(_ session: SessionRow) -> String {
        "cs-\(session.id)"
    }

    /// "Waiting · 2 h" or "Running · 12 min".
    public static func detail(_ session: SessionRow, now: Date) -> String {
        let state = session.waiting ? "Waiting" : "Running"
        guard let created = session.createdAt else { return state }
        return state + " · " + Ages.duration(from: created, to: now)
    }

    public static func more(_ count: Int) -> String {
        "\(count) More in Panel"
    }

    /// "5h 40% · 7d 72% · resets Nov 25, 00:00": how much of each window is used, and when the
    /// most used one resets. The checkmark marks the active account.
    public static func detail(_ usage: Account.Usage?, now: Date, timeZone: TimeZone = .current) -> String {
        let windows: [(name: String, used: Int, resetsAt: Date?)] =
            [("5h", usage?.fiveHour), ("7d", usage?.sevenDay)].compactMap { name, window in
                guard let window, let pct = window.pct else { return nil }
                return (name, UsageRing.used(pct: pct), window.resetsAt)
            }
        var line = windows.isEmpty
            ? "Usage unknown"
            : windows.map { "\($0.name) \($0.used)%" }.joined(separator: " · ")
        if let reset = windows.max(by: { $0.used < $1.used })?.resetsAt {
            line += " · resets " + Ages.moment(reset, now: now, timeZone: timeZone)
        }
        return line
    }
}

/// What choosing an account's menu item does.
public enum MenuAccountAction: Equatable, Sendable {
    case switchTo(number: Int, name: String)
    case openAgent(String)
    case nothing

    public var switches: Bool {
        if case .switchTo = self { true } else { false }
    }
}

/// The menu's Accounts section: a group per agent with accounts, Claude first, one item per
/// account, the active one checked. Only Claude's items switch; any other opens
/// its agent's page in Settings > Agents.
public struct MenuAccountsPlan: Equatable, Sendable {
    public struct Item: Equatable, Sendable {
        public let name: String
        public let detail: String
        public let checked: Bool
        public let fiveHourPct: Double?
        public let sevenDayPct: Double?
        public let action: MenuAccountAction
    }

    public struct Group: Equatable, Sendable {
        public let agent: String
        public let title: String
        public let items: [Item]
    }

    public let groups: [Group]
    /// The "Auto-switch on" line.
    public let showsAutoSwitch: Bool

    /// Nil when the owner hides accounts or there are none. `canSwitch`: the agent takes
    /// `accounts switch`.
    public static func make(
        status: AgentStatus, shown: Bool, canSwitch: Bool, now: Date, timeZone: TimeZone = .current
    ) -> MenuAccountsPlan? {
        guard shown else { return nil }
        let groups = AccountsDisplay.agentOrder(status).compactMap { agent -> Group? in
            let items = status.accounts.filter { $0.agent == agent }.map { entry in
                let row = AccountsDisplay.row(entry, now: now, timeZone: timeZone)
                let action: MenuAccountAction =
                    if agent != AccountsDisplay.claude || !canSwitch { .openAgent(agent) }
                    else if row.canSwitch { .switchTo(number: row.id, name: row.name) }
                    else { .nothing }
                return Item(
                    name: row.name,
                    detail: entry.signedIn
                        ? MenuRows.detail(entry.usage, now: now, timeZone: timeZone) : "Not signed in",
                    checked: entry.active, fiveHourPct: row.fiveHourPct, sevenDayPct: row.sevenDayPct,
                    action: action
                )
            }
            return items.isEmpty ? nil : Group(agent: agent, title: AccountsDisplay.title(agent: agent), items: items)
        }
        guard !groups.isEmpty else { return nil }
        return MenuAccountsPlan(groups: groups, showsAutoSwitch: status.cswap?.autoRunning == true)
    }
}
