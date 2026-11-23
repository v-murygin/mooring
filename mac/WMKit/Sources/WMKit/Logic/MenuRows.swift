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

    public static func heading(live: Int) -> String {
        switch live {
        case 0: "No live sessions"
        case 1: "1 live session"
        default: "\(live) live sessions"
        }
    }

    public static func title(_ session: SessionRow) -> String {
        "cs-\(session.id)"
    }

    /// "Waits for you - 2 h" or "Running - 12 min".
    public static func detail(_ session: SessionRow, now: Date) -> String {
        let state = session.waiting ? "Waits for you" : "Running"
        guard let created = session.createdAt else { return state }
        return state + " - " + Ages.duration(from: created, to: now)
    }

    public static func more(_ count: Int) -> String {
        "Show \(count) More in Panel"
    }

    /// The alias, else the email's local part.
    public static func name(_ account: Account) -> String {
        if let alias = account.alias, !alias.isEmpty { return alias }
        if let local = account.email?.split(separator: "@").first, !local.isEmpty { return String(local) }
        return account.number.map { "Account \($0)" } ?? "Account"
    }

    /// "Active - 5 h: 40 % used, 7 d: 72 % used - resets Nov 25, 00:00": how much of each
    /// window is used, and when the most used one resets.
    public static func detail(_ account: Account, now: Date, timeZone: TimeZone = .current) -> String {
        let windows: [(name: String, used: Int, resetsAt: Date?)] =
            [("5 h", account.usage?.fiveHour), ("7 d", account.usage?.sevenDay)].compactMap { name, window in
                guard let window, let pct = window.pct else { return nil }
                return (name, UsageRing.used(pct: pct), window.resetsAt)
            }
        var usage = windows.isEmpty
            ? "Usage not known"
            : windows.map { "\($0.name): \($0.used) % used" }.joined(separator: ", ")
        if let reset = windows.max(by: { $0.used < $1.used })?.resetsAt {
            usage += " - resets " + Ages.moment(reset, now: now, timeZone: timeZone)
        }
        return account.active ? "Active - " + usage : usage
    }
}

/// What choosing an account's menu item does.
public enum MenuAccountAction: Equatable, Sendable {
    case switchTo(number: Int, name: String)
    case openSettings
    case nothing

    public var switches: Bool {
        if case .switchTo = self { true } else { false }
    }
}

/// The menu's Accounts section: one item per account, the active one checked.
public struct MenuAccountsPlan: Equatable, Sendable {
    public struct Item: Equatable, Sendable {
        public let name: String
        public let detail: String
        public let checked: Bool
        public let account: Account
        public let action: MenuAccountAction
    }

    public let items: [Item]
    /// The "Auto-switch on" line.
    public let showsAutoSwitch: Bool
    /// The item that opens Settings > Accounts, when choosing an account switches instead.
    public let settingsItem: String?

    /// Nil when the owner hides accounts or there are none.
    public static func make(
        accounts: AccountsSnapshot, shown: Bool, canSwitch: Bool, now: Date, timeZone: TimeZone = .current
    ) -> MenuAccountsPlan? {
        guard shown, !accounts.accounts.isEmpty else { return nil }
        let items = accounts.accounts.map { account in
            let name = MenuRows.name(account)
            let action: MenuAccountAction =
                if !canSwitch { .openSettings }
                else if account.active { .nothing }
                else if let number = account.number { .switchTo(number: number, name: name) }
                else { .nothing }
            return Item(
                name: name, detail: MenuRows.detail(account, now: now, timeZone: timeZone),
                checked: account.active, account: account, action: action
            )
        }
        return MenuAccountsPlan(
            items: items, showsAutoSwitch: accounts.autoRunning,
            settingsItem: canSwitch ? "Accounts Settings…" : nil
        )
    }
}
