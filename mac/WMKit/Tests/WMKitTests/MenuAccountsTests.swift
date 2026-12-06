import Foundation
import Testing
import WMKit

struct MenuAccountsTests {
    private let now = utc("2026-11-22T15:43:00Z")
    private let newYork = TimeZone(identifier: "America/New_York")!

    private func entry(_ agent: String, _ id: Int, _ label: String, active: Bool, _ five: Double, _ seven: Double)
        -> [String: Any]
    {
        [
            "agent": agent, "id": id, "label": label, "active": active, "signed_in": true,
            "usage": [
                "fiveHour": ["pct": five, "resetsAt": "2026-11-22T19:00:00Z"],
                "sevenDay": ["pct": seven, "resetsAt": "2026-11-25T05:00:00Z"],
            ],
        ]
    }

    private func status(
        autoRunning: Bool = false, active: Int = 2, extra: [[String: Any]] = []
    ) throws -> AgentStatus {
        try ContractFiles.decode(AgentStatus.self, "status-v1.json") { object in
            object["accounts"] = [
                entry("claude", 1, "work", active: active == 1, 40, 72),
                entry("claude", 2, "home", active: active == 2, 10, 20),
            ] + extra
            var cswap = object["cswap"] as! [String: Any]
            cswap["auto_running"] = autoRunning
            object["cswap"] = cswap
        }
    }

    private func plan(_ status: AgentStatus, show: Bool = true, canSwitch: Bool = true) -> MenuAccountsPlan? {
        MenuAccountsPlan.make(status: status, shown: show, canSwitch: canSwitch, now: now, timeZone: newYork)
    }

    private func claudeItems(_ plan: MenuAccountsPlan?) throws -> [MenuAccountsPlan.Item] {
        try #require(plan?.groups.first { $0.agent == "claude" }).items
    }

    @Test func theMenuHasNoAccountsSectionWhenThePreferenceHidesThemNorAnAutoSwitchLine() throws {
        let running = try status(autoRunning: true)

        #expect(plan(running, show: false) == nil)
        #expect(plan(running, show: true)?.showsAutoSwitch == true)
        #expect(plan(try status(autoRunning: false))?.showsAutoSwitch == false)
    }

    @Test func anEmptyListOfAccountsHasNoSection() throws {
        let empty = try ContractFiles.decode(AgentStatus.self, "status-v1.json") { $0["accounts"] = [] }

        #expect(plan(empty) == nil)
    }

    @Test func theActiveAccountIsChecked() throws {
        let items = try claudeItems(plan(try status(active: 2)))

        #expect(items.map(\.checked) == [false, true])
        #expect(items.map(\.name) == ["work", "home"])
        #expect(items[0].detail == "5h 40% · 7d 72% · resets Nov 25, 00:00")
        #expect(items[1].detail == "5h 10% · 7d 20% · resets Nov 25, 00:00")
        #expect(items[0].fiveHourPct == 40 && items[0].sevenDayPct == 72)
    }

    @Test func choosingAnInactiveAccountSwitchesAndTheActiveOneDoesNothing() throws {
        let items = try claudeItems(plan(try status(active: 2)))

        #expect(items[0].action == .switchTo(number: 1, name: "work"))
        #expect(items[1].action == .nothing)
    }

    @Test func anAgentWithoutSwitchingOpensItsSettingsPageAndKeepsTheSwitchInThePanel() throws {
        let items = try claudeItems(plan(try status(), canSwitch: false))

        #expect(items.map(\.action) == [.openAgent("claude"), .openAgent("claude")])
        #expect(AccountSwitchText.keepsPanelButton(canSwitch: false))
        #expect(!AccountSwitchText.keepsPanelButton(canSwitch: true))
    }

    @Test func onlyASwitchWaitsForTheLock() throws {
        let items = try claudeItems(plan(try status(active: 2)))

        #expect(items.map(\.action.switches) == [true, false])
        #expect(!MenuAccountAction.openAgent("codex").switches)
    }

    @Test func menuGroupsByAgent() throws {
        var signedOut = entry("codex", 2, "Codex 2", active: false, 0, 0)
        signedOut["signed_in"] = false
        signedOut["usage"] = NSNull()
        let plan = try #require(plan(try status(extra: [
            entry("codex", 1, "b@example.com", active: true, 12, 30), signedOut,
        ])))

        #expect(plan.groups.map(\.agent) == ["claude", "codex"])
        #expect(plan.groups.map(\.title) == ["Claude Code", "Codex"])
        let codex = plan.groups[1].items
        #expect(codex.map(\.name) == ["b@example.com", "Codex 2"])
        #expect(codex.map(\.action) == [.openAgent("codex"), .openAgent("codex")])
        #expect(codex.map(\.checked) == [true, false])
        #expect(codex[1].detail == "Not signed in")
    }

    @Test func theFootnoteOnlyPromisesSwitchingHereWhenTheAgentCanDoIt() {
        #expect(AccountSwitchText.menuFootnote(canSwitch: true)
            == "The menu lists each agent's accounts and switches Claude's; so do Claude Code's page and the panel.")
        #expect(AccountSwitchText.menuFootnote(canSwitch: false)
            == "The menu lists each agent's accounts; switch Claude's in the panel.")
    }

    @Test func theConfirmTextWithoutAutoSwitch() {
        let confirm = AccountSwitchText.confirm(name: "work", autoRunning: false)

        #expect(confirm.title == "Switch to work?")
        #expect(confirm.message
            == "This changes the Claude account of every Claude Code session on this Mac, also the ones running now.")
    }

    @Test func theConfirmTextWithAutoSwitchSaysItMaySwitchAgain() {
        let confirm = AccountSwitchText.confirm(name: "work", autoRunning: true)

        #expect(confirm.message
            == "This changes the Claude account of every Claude Code session on this Mac, also the ones running now."
            + " Auto-switch is on and may switch again when a limit is near.")
    }

    @Test func switchIsTheDefaultButtonAndCancelFollows() {
        let confirm = AccountSwitchText.confirm(name: "work", autoRunning: false)

        #expect(confirm.buttons == ["Switch", "Cancel"])
    }
}
