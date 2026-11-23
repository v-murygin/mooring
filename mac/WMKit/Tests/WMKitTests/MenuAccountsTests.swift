import Foundation
import Testing
import WMKit

struct MenuAccountsTests {
    private let now = utc("2026-11-22T15:43:00Z")
    private let newYork = TimeZone(identifier: "America/New_York")!

    private func snapshot(autoRunning: Bool = false, active: Int = 2) throws -> AccountsSnapshot {
        func account(_ number: Int, _ alias: String, _ five: Double, _ seven: Double) -> [String: Any] {
            [
                "number": number, "email": "\(alias)@example.com", "alias": alias, "active": number == active,
                "usage": [
                    "fiveHour": ["pct": five, "resetsAt": "2026-11-22T19:00:00Z"],
                    "sevenDay": ["pct": seven, "resetsAt": "2026-11-25T05:00:00Z"],
                ],
                "login_expires_at": NSNull(),
            ]
        }
        let object: [String: Any] = [
            "read_at": "2026-11-22T15:42:00Z", "active": active, "auto_running": autoRunning,
            "accounts": [account(1, "work", 40, 72), account(2, "home", 10, 20)],
        ]
        return try ContractDecoder.make().decode(AccountsSnapshot.self, from: ContractFiles.json(object))
    }

    private func plan(
        _ accounts: AccountsSnapshot, show: Bool = true, canSwitch: Bool = true
    ) -> MenuAccountsPlan? {
        MenuAccountsPlan.make(
            accounts: accounts, shown: show, canSwitch: canSwitch, now: now, timeZone: newYork
        )
    }

    @Test func theMenuHasNoAccountsSectionWhenThePreferenceHidesThemNorAnAutoSwitchLine() throws {
        let running = try snapshot(autoRunning: true)

        #expect(plan(running, show: false) == nil)
        #expect(plan(running, show: true)?.showsAutoSwitch == true)
        #expect(plan(try snapshot(autoRunning: false))?.showsAutoSwitch == false)
    }

    @Test func anEmptyListOfAccountsHasNoSection() throws {
        let empty = try ContractDecoder.make().decode(
            AccountsSnapshot.self,
            from: ContractFiles.json(["active": NSNull(), "auto_running": false, "accounts": []])
        )

        #expect(plan(empty) == nil)
    }

    @Test func theActiveAccountIsChecked() throws {
        let items = try #require(plan(try snapshot(active: 2))).items

        #expect(items.map(\.checked) == [false, true])
        #expect(items.map(\.name) == ["work", "home"])
        #expect(items[0].detail == "5 h: 40 % used, 7 d: 72 % used - resets Nov 25, 00:00")
        #expect(items[1].detail == "Active - 5 h: 10 % used, 7 d: 20 % used - resets Nov 25, 00:00")
    }

    @Test func choosingAnInactiveAccountSwitchesAndTheActiveOneDoesNothing() throws {
        let plan = try #require(plan(try snapshot(active: 2)))

        #expect(plan.items[0].action == .switchTo(number: 1, name: "work"))
        #expect(plan.items[1].action == .nothing)
        #expect(plan.settingsItem == "Accounts Settings…")
    }

    @Test func anAgentWithoutSwitchingOpensSettingsAccountsAndKeepsTheSwitchInThePanel() throws {
        let plan = try #require(plan(try snapshot(), canSwitch: false))

        #expect(plan.items.map(\.action) == [.openSettings, .openSettings])
        #expect(plan.settingsItem == nil)
        #expect(AccountSwitchText.keepsPanelButton(canSwitch: false))
        #expect(!AccountSwitchText.keepsPanelButton(canSwitch: true))
    }

    @Test func onlyASwitchWaitsForTheLock() throws {
        let plan = try #require(plan(try snapshot(active: 2)))

        #expect(plan.items.map(\.action.switches) == [true, false])
        #expect(!MenuAccountAction.openSettings.switches)
    }

    @Test func theFootnoteOnlyPromisesSwitchingHereWhenTheAgentCanDoIt() {
        #expect(AccountSwitchText.menuFootnote(canSwitch: true)
            == "Accounts stay here; you can switch them here or in the panel.")
        #expect(AccountSwitchText.menuFootnote(canSwitch: false)
            == "Accounts stay here; you can switch them in the panel.")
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
