import Foundation

/// One cswap account as Settings > Accounts shows it.
public struct AccountRow: Equatable, Sendable {
    public let name: String
    public let email: String?
    public let active: Bool
    public let number: Int?
    /// Percent used of each window, for the rings.
    public let fiveHourPct: Double?
    public let sevenDayPct: Double?
    /// "5 hours: 40 % used, resets 14:00", one per window cswap reported.
    public let windows: [String]
    /// "5-hour window: 40 % used, 7-day window: 72 % used", for the rings.
    public let ringDescription: String
    public let loginExpires: String?
}

public enum AccountsDisplay {
    /// The alias, else the part of the email before the @.
    public static func name(_ account: Account) -> String {
        if let alias = account.alias, !alias.isEmpty { return alias }
        if let local = account.email?.split(separator: "@").first, !local.isEmpty { return String(local) }
        return account.number.map { "Account \($0)" } ?? "Account"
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

    public static func row(_ account: Account, now: Date, timeZone: TimeZone = .current) -> AccountRow {
        let named = [("5 hours", account.usage?.fiveHour), ("7 days", account.usage?.sevenDay)]
        let windows = named.compactMap { name, window -> String? in
            guard let pct = window?.pct else { return nil }
            let reset = window?.resetsAt
                .map { ", resets " + Ages.moment($0, now: now, timeZone: timeZone) } ?? ""
            return "\(name): \(UsageRing.used(pct: pct)) % used" + reset
        }
        return AccountRow(
            name: name(account),
            email: account.email,
            active: account.active,
            number: account.number,
            fiveHourPct: account.usage?.fiveHour?.pct,
            sevenDayPct: account.usage?.sevenDay?.pct,
            windows: windows,
            ringDescription: ringDescription(
                fiveHour: account.usage?.fiveHour?.pct, sevenDay: account.usage?.sevenDay?.pct
            ),
            loginExpires: account.loginExpiresAt.map {
                "Login expires " + Ages.moment($0, now: now, timeZone: timeZone)
            }
        )
    }

    public static func lastRead(_ readAt: Date?, now: Date) -> String {
        readAt.map { "Last read by the agent " + Ages.ago($0, now: now) } ?? "Not read by the agent yet"
    }
}

extension StatusStore {
    /// The accounts the agent last read, with the store's clock.
    public var accountRows: [AccountRow] {
        agent?.accounts?.accounts.map { AccountsDisplay.row($0, now: now()) } ?? []
    }

    public var accountsLastRead: String {
        AccountsDisplay.lastRead(agent?.accounts?.readAt, now: now())
    }
}
