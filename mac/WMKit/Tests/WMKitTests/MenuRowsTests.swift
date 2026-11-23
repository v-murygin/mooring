import Foundation
import Testing
import WMKit

struct MenuRowsTests {
    static let now = utc("2026-11-22T15:43:00Z")
    static let newYork = TimeZone(identifier: "America/New_York")!

    private static func session(_ id: Int, alive: Bool = true, waiting: Bool = false, created: String?)
        -> [String: Any]
    {
        ["id": id, "generation": 0, "alive": alive, "waiting": waiting, "created_at": created ?? NSNull()]
    }

    private static func agent(sessions: [[String: Any]]) throws -> AgentStatus {
        try ContractFiles.decode(AgentStatus.self, "status-v1.json") { $0["sessions"] = sessions }
    }

    private static func account(
        alias: String?, email: String?, active: Bool = false,
        fiveHour: (Double, String)?, sevenDay: (Double, String)?
    ) throws -> Account {
        func window(_ value: (Double, String)?) -> Any {
            value.map { ["pct": $0.0, "resetsAt": $0.1] as [String: Any] } ?? NSNull()
        }
        let object: [String: Any] = [
            "number": 1, "email": email ?? NSNull(), "alias": alias ?? NSNull(), "active": active,
            "usage": ["fiveHour": window(fiveHour), "sevenDay": window(sevenDay)],
            "login_expires_at": NSNull(),
        ]
        return try ContractDecoder.make().decode(Account.self, from: ContractFiles.json(object))
    }

    @Test func liveSessionsComeNewestFirstAndDeadPanesAreLeftOut() throws {
        let agent = try Self.agent(sessions: [
            Self.session(40, created: "2026-11-22T10:00:00Z"),
            Self.session(41, alive: false, created: "2026-11-22T15:00:00Z"),
            Self.session(42, created: "2026-11-22T14:00:00Z"),
            Self.session(43, created: nil),
        ])

        let rows = MenuRows.sessions(agent)

        #expect(rows.shown.map(\.id) == [42, 40, 43])
        #expect(rows.more == 0)
    }

    @Test func fiveSessionsShowAndTheRestAreCounted() throws {
        let agent = try Self.agent(sessions: (1...8).map {
            Self.session($0, created: "2026-11-22T1\($0):00:00Z")
        })

        let rows = MenuRows.sessions(agent)

        #expect(rows.shown.map(\.id) == [8, 7, 6, 5, 4])
        #expect(rows.more == 3)
        #expect(MenuRows.more(rows.more) == "Show 3 More in Panel")
    }

    @Test func aSessionRowSaysWhetherItWaitsAndItsAge() throws {
        let agent = try Self.agent(sessions: [
            Self.session(42, waiting: true, created: "2026-11-22T13:30:00Z"),
            Self.session(43, created: "2026-11-22T15:31:00Z"),
            Self.session(44, created: nil),
        ])

        #expect(agent.sessions.map(MenuRows.title) == ["cs-42", "cs-43", "cs-44"])
        #expect(agent.sessions.map { MenuRows.detail($0, now: Self.now) }
            == ["Waits for you - 2 h", "Running - 12 min", "Running"])
    }

    @Test func theSessionsHeadingCountsLiveOnes() {
        #expect(MenuRows.heading(live: 0) == "No live sessions")
        #expect(MenuRows.heading(live: 1) == "1 live session")
        #expect(MenuRows.heading(live: 4) == "4 live sessions")
    }

    @Test func anAccountIsNamedByItsAliasElseTheEmailsLocalPart() throws {
        let named = try Self.account(alias: "work", email: "a@example.com", fiveHour: nil, sevenDay: nil)
        let unnamed = try Self.account(alias: nil, email: "dev@example.com", fiveHour: nil, sevenDay: nil)
        let blank = try Self.account(alias: nil, email: nil, fiveHour: nil, sevenDay: nil)

        #expect(MenuRows.name(named) == "work")
        #expect(MenuRows.name(unnamed) == "dev")
        #expect(MenuRows.name(blank) == "Account 1")
    }

    @Test func anAccountSaysHowMuchIsUsedAndWhenTheMostUsedWindowResets() throws {
        let account = try Self.account(
            alias: "work", email: nil, active: true,
            fiveHour: (40, "2026-11-22T19:00:00Z"), sevenDay: (72, "2026-11-25T05:00:00Z")
        )

        #expect(MenuRows.detail(account, now: Self.now, timeZone: Self.newYork)
            == "Active - 5 h: 40 % used, 7 d: 72 % used - resets Nov 25, 00:00")
    }

    @Test func theResetIsThatOfTheMostUsedWindow() throws {
        let account = try Self.account(
            alias: "work", email: nil,
            fiveHour: (95, "2026-11-22T19:00:00Z"), sevenDay: (30, "2026-11-25T05:00:00Z")
        )

        #expect(MenuRows.detail(account, now: Self.now, timeZone: Self.newYork)
            == "5 h: 95 % used, 7 d: 30 % used - resets 14:00")
    }

    @Test func anAccountWithoutUsageSaysSo() throws {
        let account = try Self.account(alias: "work", email: nil, fiveHour: nil, sevenDay: nil)

        #expect(MenuRows.detail(account, now: Self.now, timeZone: Self.newYork) == "Usage not known")
    }
}
