import Foundation
import Testing
import WMKit

struct AccountsDisplayTests {
    private let now = utc("2026-11-22T05:01:20Z")
    private let berlin = TimeZone(identifier: "Europe/Berlin")!

    private func window(_ value: (Double, String)?) -> Any {
        value.map { ["pct": $0.0, "resetsAt": $0.1] } ?? NSNull()
    }

    private func account(
        alias: String? = nil, email: String? = "a@example.com", number: Int? = 1,
        fiveHour: (Double, String)? = nil, sevenDay: (Double, String)? = nil
    ) throws -> Account {
        let object: [String: Any] = [
            "number": number as Any? ?? NSNull(), "email": email as Any? ?? NSNull(),
            "alias": alias as Any? ?? NSNull(), "active": false,
            "usage": ["fiveHour": window(fiveHour), "sevenDay": window(sevenDay)],
            "login_expires_at": "2026-12-20T00:00:00Z",
        ]
        return try ContractDecoder.make().decode(Account.self, from: ContractFiles.json(object))
    }

    private func entry(
        _ agent: String = "claude", id: Int = 1, label: String? = "work", active: Bool = false,
        signedIn: Bool = true, fiveHour: (Double, String)? = nil, sevenDay: (Double, String)? = nil
    ) -> [String: Any] {
        [
            "agent": agent, "id": id, "label": label as Any? ?? NSNull(), "active": active,
            "signed_in": signedIn,
            "usage": ["fiveHour": window(fiveHour), "sevenDay": window(sevenDay)],
        ]
    }

    private func decodeEntry(_ object: [String: Any]) throws -> AccountEntry {
        try ContractDecoder.make().decode(AccountEntry.self, from: ContractFiles.json(object))
    }

    private func status(
        agents: [String], accounts: [[String: Any]], signedOut: [String] = []
    ) throws -> AgentStatus {
        try ContractFiles.decode(AgentStatus.self, "status-v1.json") { object in
            object["agents"] = agents.map {
                ["agent": $0, "version": "1.0.0", "signed_in": !signedOut.contains($0), "models": 1,
                 "min_version": NSNull(), "below_min": false] as [String: Any]
            }
            object["accounts"] = accounts
        }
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

    @Test func eachWindowSaysHowMuchIsUsedAndWhenItResets() throws {
        let row = AccountsDisplay.row(
            try decodeEntry(entry(fiveHour: (40, "2026-11-22T07:00:00Z"), sevenDay: (72, "2026-11-25T00:00:00Z"))),
            cswap: try account(alias: "work"), now: now, timeZone: berlin
        )

        #expect(row.windows == [
            "5 hours: 40 % used, resets 08:00",
            "7 days: 72 % used, resets Nov 25, 01:00",
        ])
        #expect(row.name == "work")
        #expect(row.email == "a@example.com")
        #expect(row.loginExpires == "Login expires Dec 20, 01:00")
    }

    @Test func aLabelThatIsTheEmailShowsItOnce() throws {
        let row = AccountsDisplay.row(
            try decodeEntry(entry(label: "a@example.com")), cswap: try account(), now: now
        )

        #expect(row.name == "a@example.com")
        #expect(row.email == nil)
    }

    @Test func noLabelNamesTheAgentAndTheNumber() throws {
        #expect(AccountsDisplay.row(try decodeEntry(entry("codex", id: 2, label: nil)), now: now).name == "Codex 2")
        #expect(AccountsDisplay.row(try decodeEntry(entry("pi", id: 1, label: "")), now: now).name == "pi 1")
    }

    @Test func theRingsReadTheUsedPercentOfEachWindow() throws {
        let both = try decodeEntry(
            entry(fiveHour: (40, "2026-11-22T07:00:00Z"), sevenDay: (72, "2026-11-25T00:00:00Z"))
        )
        let fiveOnly = try decodeEntry(entry(fiveHour: (40, "2026-11-22T07:00:00Z")))

        #expect(AccountsDisplay.ringDescription(fiveHour: 40, sevenDay: 72)
            == "5-hour window: 40 % used, 7-day window: 72 % used")
        #expect(AccountsDisplay.row(both, now: now).ringDescription
            == "5-hour window: 40 % used, 7-day window: 72 % used")
        #expect(AccountsDisplay.row(fiveOnly, now: now).ringDescription
            == "5-hour window: 40 % used, 7-day window: unknown")
    }

    @Test func groupsByAgentClaudeFirst() throws {
        let status = try status(
            agents: ["codex", "claude", "hermes"],
            accounts: [entry("codex", id: 1), entry("pi", id: 1), entry("claude", id: 2), entry("claude", id: 1)]
        )

        let groups = AccountsDisplay.groups(status, now: now)

        #expect(groups.map(\.agent) == ["claude", "codex", "pi"])
        #expect(groups.map(\.title) == ["Claude Code", "Codex", "pi"])
        #expect(groups[0].rows.map(\.id) == [2, 1])
        #expect(AccountsDisplay.agentOrder(status) == ["claude", "codex", "hermes", "pi"])
    }

    @Test func onlyClaudeSwitches() throws {
        let status = try status(
            agents: ["claude", "codex"],
            accounts: [entry("claude", id: 1, active: true), entry("claude", id: 2),
                       entry("codex", id: 1, active: true), entry("codex", id: 2)]
        )

        let groups = AccountsDisplay.groups(status, now: now)

        #expect(groups[0].rows.map(\.canSwitch) == [false, true])
        #expect(groups[1].rows.map(\.canSwitch) == [false, false])
    }

    @Test func codexLabelAndRings() throws {
        let status = try ContractFiles.decode(AgentStatus.self, "status-v1.json")

        let codex = try #require(AccountsDisplay.groups(status, now: now).first { $0.agent == "codex" })

        #expect(codex.title == "Codex")
        let row = try #require(codex.rows.first)
        #expect(row.name == "b@example.com")
        #expect(row.email == nil && row.loginExpires == nil)
        #expect(row.active && row.signedIn)
        #expect(row.fiveHourPct == 12 && row.sevenDayPct == nil)
        #expect(row.ringDescription == "5-hour window: 12 % used, 7-day window: unknown")
    }

    @Test func theClaudeRowTakesCswapsEmailAndExpiry() throws {
        let status = try ContractFiles.decode(AgentStatus.self, "status-v1.json")

        let claude = try #require(AccountsDisplay.groups(status, now: now).first)

        #expect(claude.agent == "claude")
        #expect(claude.rows.map(\.name) == ["work"])
        #expect(claude.rows[0].email == "a@example.com")
        #expect(claude.rows[0].loginExpires != nil)
    }

    @Test func theAgentsLastReadIsAnAge() {
        #expect(AccountsDisplay.lastRead(utc("2026-11-22T05:00:40Z"), now: now)
            == "Last read by the agent 40 s ago")
        #expect(AccountsDisplay.lastRead(nil, now: now) == "Not read by the agent yet")
    }

    // MARK: The agent's page

    private func rows(_ page: AgentPageAccounts) -> [AccountRow] {
        guard case .rows(let rows) = page else {
            Issue.record("expected rows, got \(page)")
            return []
        }
        return rows
    }

    @Test func anAgentWithoutAccountEntriesShowsOneAccountFromItsCatalogEntry() throws {
        let read = try status(agents: ["claude", "hermes", "opencode"], accounts: [], signedOut: ["opencode"])

        let hermes = rows(AccountsDisplay.page(agent: "hermes", status: read, now: now))
        let opencode = rows(AccountsDisplay.page(agent: "opencode", status: read, now: now))

        #expect(hermes.map(\.id) == [1])
        #expect(hermes.map(\.signedIn) == [true])
        #expect(hermes.map(\.name) == ["Signed in"])
        #expect(hermes.first?.windows.isEmpty == true && hermes.first?.fiveHourPct == nil)
        #expect(hermes.first?.canSwitch == false)
        #expect(opencode.map(\.signedIn) == [false])
    }

    @Test func claudeWithoutCswapShowsTheOneAccountClaudeReports() throws {
        let read = try status(agents: ["claude"], accounts: [])

        let claude = rows(AccountsDisplay.page(agent: "claude", status: read, now: now))

        #expect(claude.map(\.id) == [1])
        #expect(claude.map(\.signedIn) == [true])
    }

    @Test func accountEntriesComeBeforeTheCatalog() throws {
        let read = try status(agents: ["claude", "codex"], accounts: [entry("claude", id: 2, label: "work")])

        let claude = rows(AccountsDisplay.page(agent: "claude", status: read, now: now))

        #expect(claude.map(\.id) == [2])
        #expect(claude.map(\.name) == ["work"])
    }

    @Test func notReadYetWithoutAStatusOrACatalogEntry() throws {
        let read = try status(agents: ["codex"], accounts: [])

        #expect(AccountsDisplay.page(agent: "claude", status: nil, now: now) == .notRead)
        #expect(AccountsDisplay.page(agent: "hermes", status: read, now: now) == .notRead)
    }

    /// The probe reports an agent below its minimum version as signed out; Sign In cannot fix that.
    @Test func anAgentBelowItsMinimumVersionAsksForAnUpdateNotASignIn() throws {
        let read = try ContractFiles.decode(AgentStatus.self, "status-v1.json") { object in
            object["agents"] = [
                ["agent": "hermes", "version": "0.1.0", "signed_in": false, "models": 0,
                 "min_version": "0.23.0", "below_min": true] as [String: Any],
            ]
            object["accounts"] = []
        }

        #expect(AccountsDisplay.page(agent: "hermes", status: read, now: now)
            == .tooOld("Hermes Agent is older than the version Mooring needs. Update it, then sign in if it asks."))
    }
}
