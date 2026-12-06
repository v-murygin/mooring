import Foundation
import Testing
@testable import WMKit

struct AgentListRowsTests {
    private func tool(
        _ id: String, found: Bool = true, version: String? = "1.0.0", update: String? = nil,
        latest: String? = nil, group: String = "agent"
    ) throws -> ToolRow {
        try ToolFixtures.tool("codex") {
            $0["id"] = id
            $0["name"] = id.capitalized
            $0["group"] = group
            $0["found"] = found
            $0["version"] = version as Any? ?? NSNull()
            $0["update"] = update as Any? ?? NSNull()
            $0["latest"] = latest.map { ["version": $0, "checked_at": "2026-11-22T05:00:00Z"] } as Any? ?? NSNull()
        }
    }

    private func account(_ agent: String, id: Int = 1, active: Bool = false, signedIn: Bool = true) -> [String: Any] {
        [
            "agent": agent, "id": id, "label": "\(agent) \(id)", "active": active, "signed_in": signedIn,
            "usage": ["fiveHour": NSNull(), "sevenDay": NSNull()],
        ]
    }

    /// One catalog entry: (agent, signed in, below its minimum version).
    private func status(
        accounts: [[String: Any]], catalog: [(String, Bool, Bool)] = []
    ) throws -> AgentStatus {
        try ContractFiles.decode(AgentStatus.self, "status-v1.json") { object in
            object["agents"] = catalog.map { agent, signedIn, belowMin in
                ["agent": agent, "version": "1.0.0", "signed_in": signedIn, "models": 1,
                 "min_version": NSNull(), "below_min": belowMin] as [String: Any]
            }
            object["accounts"] = accounts
        }
    }

    private func make(
        _ tools: [ToolRow], accounts: [[String: Any]] = [], catalog: [(String, Bool, Bool)] = [],
        custom: [CustomAgent] = [], disabled: [String] = []
    ) throws -> [AgentListRow] {
        AgentListRows.make(
            tools: tools, status: try status(accounts: accounts, catalog: catalog), now: Date(), custom: custom,
            disabled: disabled
        )
    }

    @Test func stateOrderNotInstalledFirst() throws {
        let row = try tool("codex", found: false, version: nil, update: "available", latest: "0.174.0")
        #expect(try make([row], accounts: [account("codex", signedIn: false)])[0].state == .notInstalled)
    }

    @Test func notSignedInBeatsUpdate() throws {
        let row = try tool("codex", version: "0.100.0", update: "available", latest: "0.174.0")
        let accounts = [account("codex", id: 1, signedIn: false), account("codex", id: 2, signedIn: false)]
        #expect(try make([row], accounts: accounts)[0].state == .notSignedIn)
    }

    @Test func oneSignedInAccountIsSignedIn() throws {
        let row = try tool("codex", version: "0.174.0")
        let accounts = [account("codex", id: 1, signedIn: false), account("codex", id: 2)]
        #expect(try make([row], accounts: accounts)[0].state == .version("0.174.0"))
    }

    @Test func noAccountsReportedShowsVersion() throws {
        let row = try make([tool("claude", version: "2.4.5")])[0]
        #expect(row.state == .version("2.4.5"))
        #expect(row.account == nil)
    }

    @Test func updateShowsLatest() throws {
        let row = try tool("codex", version: "0.100.0", update: "available", latest: "0.174.0")
        #expect(try make([row], accounts: [account("codex")])[0].state == .update(to: "0.174.0"))
    }

    @Test func updateWithoutLatestShowsVersion() throws {
        let row = try tool("codex", version: "0.100.0", update: "available")
        #expect(try make([row])[0].state == .version("0.100.0"))
    }

    @Test func activeAccountChosen() throws {
        let accounts = [account("codex", id: 1), account("codex", id: 2, active: true)]
        #expect(try make([tool("codex")], accounts: accounts)[0].account?.id == 2)
    }

    @Test func firstAccountWhenNoneActive() throws {
        let accounts = [account("codex", id: 1), account("codex", id: 2)]
        #expect(try make([tool("codex")], accounts: accounts)[0].account?.id == 1)
    }

    @Test func claudeHasNoSwitch() throws {
        #expect(try make([tool("claude")])[0].hasSwitch == false)
    }

    @Test func notInstalledHasNoSwitch() throws {
        #expect(try make([tool("hermes", found: false, version: nil)])[0].hasSwitch == false)
    }

    @Test func installedAgentHasSwitch() throws {
        #expect(try make([tool("codex")])[0].hasSwitch)
    }

    @Test func disabledIsOff() throws {
        let rows = try make([tool("codex"), tool("hermes")], disabled: ["hermes"])
        #expect(rows.map(\.isOn) == [true, false])
    }

    @Test func customAgentsFollowBuiltIns() throws {
        let acp = CustomAgent(name: "my-acp", label: "My ACP", command: "acp", args: [], env: [:])
        let rows = try make([tool("codex")], custom: [acp], disabled: ["my-acp"])
        let last = try #require(rows.last)
        #expect(rows.count == 2)
        #expect(last.id == "my-acp")
        #expect(last.name == "My ACP")
        #expect(last.isCustom)
        #expect(last.hasSwitch)
        #expect(last.state == .version(nil))
        #expect(last.account == nil)
        #expect(!last.isOn)
    }

    @Test func onlyAgentGroupTools() throws {
        let rows = try make([tool("codex"), tool("uv", group: "helper"), tool("cswap", group: "accounts")])
        #expect(rows.map(\.id) == ["codex"])
    }

    /// Hermes, OpenCode, agy and Claude without cswap have no account entries; the catalog says
    /// whether they are signed in, as on the agent's page.
    @Test func catalogOnlySignedOutIsNotSignedIn() throws {
        let row = try make([tool("hermes")], catalog: [("hermes", false, false)])[0]
        #expect(row.state == .notSignedIn)
        #expect(row.account == nil)
    }

    @Test func belowMinimumVersionIsNotNotSignedIn() throws {
        let row = try make(
            [tool("hermes", version: "0.1.0", update: "available", latest: "0.23.4")],
            catalog: [("hermes", false, true)]
        )[0]
        #expect(row.state == .update(to: "0.23.4"))
    }

    @Test func catalogSignedInShowsNoAccountName() throws {
        let row = try make([tool("hermes", version: "0.23.4")], catalog: [("hermes", true, false)])[0]
        #expect(row.state == .version("0.23.4"))
        #expect(row.account == nil)
    }

    @Test func notReadStatusShowsVersion() throws {
        let rows = AgentListRows.make(
            tools: [try tool("hermes", version: "0.23.4")], status: nil, now: Date(), custom: [], disabled: []
        )
        #expect(rows[0].state == .version("0.23.4"))
    }
}
