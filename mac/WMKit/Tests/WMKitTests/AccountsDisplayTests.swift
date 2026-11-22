import Foundation
import Testing
import WMKit

struct AccountsDisplayTests {
    private let now = utc("2026-11-22T05:01:20Z")
    private let berlin = TimeZone(identifier: "Europe/Berlin")!

    private func account(
        alias: String? = nil, email: String? = "a@example.com", number: Int? = 1,
        fiveHour: (Double, String)? = nil, sevenDay: (Double, String)? = nil
    ) throws -> Account {
        func window(_ value: (Double, String)?) -> Any {
            value.map { ["pct": $0.0, "resetsAt": $0.1] } ?? NSNull()
        }
        let object: [String: Any] = [
            "number": number as Any? ?? NSNull(), "email": email as Any? ?? NSNull(),
            "alias": alias as Any? ?? NSNull(), "active": false,
            "usage": ["fiveHour": window(fiveHour), "sevenDay": window(sevenDay)],
            "login_expires_at": NSNull(),
        ]
        let data = try JSONSerialization.data(withJSONObject: object)
        return try ContractDecoder.make().decode(Account.self, from: data)
    }

    @Test func aliasElseTheEmailsLocalPart() throws {
        #expect(AccountsDisplay.name(try account(alias: "work")) == "work")
        #expect(AccountsDisplay.name(try account(alias: nil, email: "b.owner@example.com")) == "b.owner")
        #expect(AccountsDisplay.name(try account(alias: "", email: "c@example.com")) == "c")
        #expect(AccountsDisplay.name(try account(alias: nil, email: nil, number: 4)) == "Account 4")
    }

    @Test func resetTimeOfTheTighterWindowInLocalTime() throws {
        let weekTighter = try account(
            fiveHour: (40, "2026-11-22T07:00:00Z"), sevenDay: (72, "2026-11-25T00:00:00Z")
        )
        let hoursTighter = try account(
            fiveHour: (95, "2026-11-22T07:00:00Z"), sevenDay: (72, "2026-11-25T00:00:00Z")
        )

        #expect(AccountsDisplay.resets(weekTighter, now: now, timeZone: berlin) == "resets Nov 25, 01:00")
        #expect(AccountsDisplay.resets(hoursTighter, now: now, timeZone: berlin) == "resets 08:00")
        #expect(AccountsDisplay.resets(try account(), now: now, timeZone: berlin) == nil)
    }

    @Test func eachWindowSaysWhatIsLeftAndWhenItResets() throws {
        let row = AccountsDisplay.row(
            try account(
                alias: "work", fiveHour: (40, "2026-11-22T07:00:00Z"), sevenDay: (72, "2026-11-25T00:00:00Z")
            ),
            now: now, timeZone: berlin
        )

        #expect(row.windows == [
            "5 hours: 60 % left, resets 08:00",
            "7 days: 28 % left, resets Nov 25, 01:00",
        ])
        #expect(row.email == "a@example.com")
    }

    @Test func theAgentsLastReadIsAnAge() {
        #expect(AccountsDisplay.lastRead(utc("2026-11-22T05:00:40Z"), now: now)
            == "Last read by the agent 40 s ago")
        #expect(AccountsDisplay.lastRead(nil, now: now) == "Not read by the agent yet")
    }
}
