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

    /// "Active - 5 h: 60 % left, 7 d: 10 % left - resets Nov 25, 00:00": what is left of each
    /// window, and when the tighter one resets.
    public static func detail(_ account: Account, now: Date, timeZone: TimeZone = .current) -> String {
        let windows: [(name: String, left: Int, resetsAt: Date?)] =
            [("5 h", account.usage?.fiveHour), ("7 d", account.usage?.sevenDay)].compactMap { name, window in
                guard let window, let pct = window.pct else { return nil }
                return (name, UsageRing.left(pct: pct), window.resetsAt)
            }
        var usage = windows.isEmpty
            ? "Usage not known"
            : windows.map { "\($0.name): \($0.left) % left" }.joined(separator: ", ")
        if let reset = windows.min(by: { $0.left < $1.left })?.resetsAt {
            usage += " - resets " + Ages.moment(reset, now: now, timeZone: timeZone)
        }
        return account.active ? "Active - " + usage : usage
    }
}
