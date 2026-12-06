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

    private func account(_ agent: String, id: Int = 1, active: Bool = false, signedIn: Bool = true) -> AccountRow {
        AccountRow(
            agent: agent, id: id, name: "\(agent) \(id)", email: nil, active: active, signedIn: signedIn,
            fiveHourPct: nil, sevenDayPct: nil, windows: [], ringDescription: "", loginExpires: nil,
            canSwitch: false
        )
    }

    private func make(
        _ tools: [ToolRow], accounts: [AccountRow] = [], custom: [CustomAgent] = [], disabled: [String] = []
    ) -> [AgentListRow] {
        let groups = Dictionary(grouping: accounts, by: \.agent).map { (agent: $0.key, title: $0.key, rows: $0.value) }
        return AgentListRows.make(tools: tools, accounts: groups, custom: custom, disabled: disabled)
    }

    @Test func stateOrderNotInstalledFirst() throws {
        let row = try tool("codex", found: false, version: nil, update: "available", latest: "0.174.0")
        #expect(make([row], accounts: [account("codex", signedIn: false)])[0].state == .notInstalled)
    }

    @Test func notSignedInBeatsUpdate() throws {
        let row = try tool("codex", version: "0.100.0", update: "available", latest: "0.174.0")
        let accounts = [account("codex", id: 1, signedIn: false), account("codex", id: 2, signedIn: false)]
        #expect(make([row], accounts: accounts)[0].state == .notSignedIn)
    }

    @Test func oneSignedInAccountIsSignedIn() throws {
        let row = try tool("codex", version: "0.174.0")
        let accounts = [account("codex", id: 1, signedIn: false), account("codex", id: 2)]
        #expect(make([row], accounts: accounts)[0].state == .version("0.174.0"))
    }

    @Test func noAccountsReportedShowsVersion() throws {
        let row = try make([tool("claude", version: "2.4.5")])[0]
        #expect(row.state == .version("2.4.5"))
        #expect(row.account == nil)
    }

    @Test func updateShowsLatest() throws {
        let row = try tool("codex", version: "0.100.0", update: "available", latest: "0.174.0")
        #expect(make([row], accounts: [account("codex")])[0].state == .update(to: "0.174.0"))
    }

    @Test func updateWithoutLatestShowsVersion() throws {
        let row = try tool("codex", version: "0.100.0", update: "available")
        #expect(make([row])[0].state == .version("0.100.0"))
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
}
