import Foundation

/// One account of one agent as its page in Settings > Agents shows it.
public struct AccountRow: Equatable, Sendable {
    public let agent: String
    /// cswap's number for Claude, the place in `codex_homes` for Codex.
    public let id: Int
    public let name: String
    /// cswap's email for a Claude account whose label is its alias.
    public let email: String?
    public let active: Bool
    public let signedIn: Bool
    /// Percent used of each window, for the rings.
    public let fiveHourPct: Double?
    public let sevenDayPct: Double?
    /// "5 hours: 40 % used, resets 14:00", one per window the agent reported.
    public let windows: [String]
    /// "5-hour window: 40 % used, 7-day window: 72 % used", for the rings.
    public let ringDescription: String
    public let loginExpires: String?
    /// Only cswap switches the account of the whole Mac, so only Claude's inactive rows switch.
    public let canSwitch: Bool
}

/// What an agent's page shows under Accounts.
public enum AgentPageAccounts: Equatable, Sendable {
    /// No status yet, or the agent is not in its catalog.
    case notRead
    /// Below its minimum version: an update, not a sign-in, is the next step.
    case tooOld(String)
    case rows([AccountRow])
}

public enum AccountsDisplay {
    public static let claude = "claude"

    /// The agent's name as the Tools tab spells it; an agent this app does not know, as is.
    public static func title(agent: String) -> String {
        switch agent {
        case "claude": "Claude Code"
        case "codex": "Codex"
        case "hermes": "Hermes Agent"
        case "agy": "Antigravity CLI"
        case "opencode": "OpenCode"
        default: agent
        }
    }

    /// What the rings read to VoiceOver: each window's used percent, or unknown.
    public static func ringDescription(fiveHour: Double?, sevenDay: Double?) -> String {
        [("5-hour window", fiveHour), ("7-day window", sevenDay)]
            .map { name, pct in pct.map { "\(name): \(UsageRing.used(pct: $0)) % used" } ?? "\(name): unknown" }
            .joined(separator: ", ")
    }

    /// The reset of the window with more used: "resets 14:00", or with the date on another day.
    public static func resets(_ account: Account, now: Date, timeZone: TimeZone = .current) -> String? {
        let windows = [account.usage?.fiveHour, account.usage?.sevenDay].compactMap { $0 }
            .filter { $0.pct != nil }
        guard let tighter = windows.max(by: { ($0.pct ?? 0) < ($1.pct ?? 0) }),
              let date = tighter.resetsAt
        else { return nil }
        return "resets " + Ages.moment(date, now: now, timeZone: timeZone)
    }

    /// One account's row; `cswap` is cswap's own record of a Claude account, for its email and
    /// login expiry.
    public static func row(
        _ entry: AccountEntry, cswap: Account? = nil, now: Date, timeZone: TimeZone = .current
    ) -> AccountRow {
        let named = [("5 hours", entry.usage?.fiveHour), ("7 days", entry.usage?.sevenDay)]
        let windows = named.compactMap { name, window -> String? in
            guard let pct = window?.pct else { return nil }
            let reset = window?.resetsAt
                .map { ", resets " + Ages.moment($0, now: now, timeZone: timeZone) } ?? ""
            return "\(name): \(UsageRing.used(pct: pct)) % used" + reset
        }
        let name = entry.label.flatMap { $0.isEmpty ? nil : $0 } ?? "\(title(agent: entry.agent)) \(entry.id)"
        return AccountRow(
            agent: entry.agent,
            id: entry.id,
            name: name,
            email: cswap?.email.flatMap { $0 == name ? nil : $0 },
            active: entry.active,
            signedIn: entry.signedIn,
            fiveHourPct: entry.usage?.fiveHour?.pct,
            sevenDayPct: entry.usage?.sevenDay?.pct,
            windows: windows,
            ringDescription: ringDescription(
                fiveHour: entry.usage?.fiveHour?.pct, sevenDay: entry.usage?.sevenDay?.pct
            ),
            loginExpires: cswap?.loginExpiresAt.map {
                "Login expires " + Ages.moment($0, now: now, timeZone: timeZone)
            },
            canSwitch: entry.agent == claude && !entry.active
        )
    }

    /// The agents in the order the app lists them: Claude first, then the rest in the order of
    /// `agents`, then any other agent with accounts in the order of `accounts`.
    public static func agentOrder(_ status: AgentStatus) -> [String] {
        var seen: Set<String> = [claude]
        var order = [claude]
        for agent in status.agents.map(\.agent) + status.accounts.map(\.agent) where seen.insert(agent).inserted {
            order.append(agent)
        }
        return order
    }

    /// One group per agent that has accounts, in `agentOrder`.
    public static func groups(
        _ status: AgentStatus, now: Date = Date(), timeZone: TimeZone = .current
    ) -> [(agent: String, title: String, rows: [AccountRow])] {
        let cswap = status.cswap?.accounts ?? []
        return agentOrder(status).compactMap { agent in
            let rows = status.accounts.filter { $0.agent == agent }.map { entry in
                row(
                    entry, cswap: agent == claude ? cswap.first { $0.number == entry.id } : nil,
                    now: now, timeZone: timeZone
                )
            }
            return rows.isEmpty ? nil : (agent, title(agent: agent), rows)
        }
    }

    /// The accounts on an agent's page: its account entries, else one account (id 1) from its
    /// catalog entry, since only cswap's and Codex's accounts are entries.
    public static func page(
        agent: String, status: AgentStatus?, now: Date, timeZone: TimeZone = .current
    ) -> AgentPageAccounts {
        guard let status else { return .notRead }
        if let group = groups(status, now: now, timeZone: timeZone).first(where: { $0.agent == agent }) {
            return .rows(group.rows)
        }
        guard let entry = status.agents.first(where: { $0.agent == agent }) else { return .notRead }
        // The probe reports an agent below its minimum version as signed out without asking it.
        if entry.belowMin {
            return .tooOld(
                "\(title(agent: agent)) is older than the version Mooring needs. Update it, then sign in if it asks."
            )
        }
        return .rows([AccountRow(
            agent: agent, id: 1, name: "Signed in", email: nil, active: false, signedIn: entry.signedIn,
            fiveHourPct: nil, sevenDayPct: nil, windows: [],
            ringDescription: ringDescription(fiveHour: nil, sevenDay: nil), loginExpires: nil, canSwitch: false
        )])
    }

    public static func lastRead(_ readAt: Date?, now: Date) -> String {
        readAt.map { "Last read by the agent " + Ages.ago($0, now: now) } ?? "Not read by the agent yet"
    }
}

extension StatusStore {
    /// Every agent's accounts, with the store's clock.
    public var accountGroups: [(agent: String, title: String, rows: [AccountRow])] {
        agent.map { AccountsDisplay.groups($0, now: now()) } ?? []
    }

    /// The accounts on an agent's page, with the store's clock.
    public func pageAccounts(agent name: String) -> AgentPageAccounts {
        AccountsDisplay.page(agent: name, status: agent, now: now())
    }

    /// When the agent last read cswap.
    public var accountsLastRead: String {
        AccountsDisplay.lastRead(agent?.cswap?.readAt, now: now())
    }
}
