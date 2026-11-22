import Foundation
import Testing
@testable import WMKit

struct ToolRowDisplayTests {
    @Test func missingRequiredIsRedAndMissingOptionalGrey() throws {
        let missingRequired = try ToolFixtures.tool("tmux") { $0["found"] = false }
        let missingOptional = try ToolFixtures.tool("gh")
        let found = try ToolFixtures.tool("uv")

        #expect(ToolRowDisplay.status(missingRequired) == .missingRequired)
        #expect(ToolRowDisplay.status(missingOptional) == .missingOptional)
        #expect(ToolRowDisplay.status(found) == .found)
    }

    @Test func aDisabledActionShowsItsUnavailableText() throws {
        let gh = try ToolFixtures.tool("gh")

        let button = ToolRowDisplay.button(ToolFixtures.action(gh, "install"), lock: nil)

        #expect(!button.enabled)
        #expect(button.help == "needs Homebrew")
    }

    @Test func aMissingToolSaysWhyItCannotBeInstalled() throws {
        let gh = try ToolFixtures.tool("gh")
        let uv = try ToolFixtures.tool("uv")

        #expect(ToolRowDisplay.unavailableLine(gh) == "Needs Homebrew")
        #expect(ToolRowDisplay.unavailableLine(uv) == nil)
    }

    @Test func aLockedButtonNamesWhatHoldsTheAgent() throws {
        let uv = try ToolFixtures.tool("uv")
        let update = ToolFixtures.action(uv, "update")

        #expect(ToolRowDisplay.button(update, lock: nil).enabled)
        let locked = ToolRowDisplay.button(update, lock: .action(BusyReason.install))
        #expect(!locked.enabled)
        #expect(locked.help == "Another install is running")
    }

    @Test func anActionKindThisAppDoesNotKnowIsShownButNeverEnabled() throws {
        let uv = try ToolFixtures.tool("uv") {
            var actions = $0["actions"] as! [[String: Any]]
            actions[0]["kind"] = "teleport"
            $0["actions"] = actions
        }

        let button = ToolRowDisplay.button(ToolFixtures.action(uv, "update"), lock: nil)

        #expect(button.title == "Update")
        #expect(!button.enabled)
    }

    @Test func signInCopiesTheCommandNotTheSecondStep() throws {
        let claude = try ToolFixtures.tool("claude")
        let brew = try ToolFixtures.tool("brew")

        #expect(ToolRowDisplay.copyText(ToolFixtures.action(claude, "signin")) == "claude")
        #expect(ToolRowDisplay.copyText(ToolFixtures.action(brew, "install")).hasPrefix("/bin/bash -c"))
    }

    @Test func theCopyRemainderKeepsTheSecondStepAsProse() throws {
        let claude = try ToolFixtures.tool("claude")
        let brew = try ToolFixtures.tool("brew")

        #expect(ToolRowDisplay.copyRemainder(ToolFixtures.action(claude, "signin")) == ", then /login")
        #expect(ToolRowDisplay.copyRemainder(ToolFixtures.action(brew, "install")) == nil)
    }

    @Test func derivedHooksRowReads13Of13() throws {
        let rows = ToolRowDisplay.derived(doctor: try ToolFixtures.doctor(), wm: try ToolFixtures.wm(), cli: "tether")

        let hooks = try #require(rows.first { $0.id == "hooks" })
        #expect(hooks.name == "Claude Code hooks")
        #expect(hooks.value == "13 of 13")
        #expect(hooks.status == .found)
        #expect(hooks.action == nil)
        let wm = try #require(rows.first { $0.id == "wm" })
        #expect(wm.name == "tether (the agent)")
        #expect(wm.value == "0.5.0")
    }

    @Test func theAgentRowIsNamedAfterTheCliFound() throws {
        let wm = try ToolFixtures.wm()

        #expect(ToolRowDisplay.derived(doctor: nil, wm: wm, cli: "wm")[1].name == "wm (the agent)")
        #expect(ToolRowDisplay.derived(doctor: nil, wm: wm, cli: "tether")[1].name == "tether (the agent)")
    }

    @Test func brokenHooksOfferRepairAndAnUnknownCheckStaysNeutral() throws {
        let broken = try ToolFixtures.doctor {
            $0["ok"] = false
            $0["detail"] = "11 of 13"
        }
        let unknown = try ToolFixtures.doctor { $0["detail"] = "Unknown: settings.json unreadable" }

        let brokenRow = ToolRowDisplay.derived(doctor: broken, wm: nil, cli: "tether")[0]
        let unknownRow = ToolRowDisplay.derived(doctor: unknown, wm: nil, cli: "tether")[0]

        #expect(brokenRow.status == .missingRequired)
        #expect(brokenRow.action == .repair)
        #expect(unknownRow.status == nil)
        #expect(unknownRow.action == nil)
    }

    @Test func withoutDoctorOrWmTheDerivedRowsAreNotKnown() {
        let rows = ToolRowDisplay.derived(doctor: nil, wm: nil, cli: "tether")

        #expect(rows.map(\.status) == [nil, nil])
        #expect(rows.map(\.value) == [nil, nil])
        #expect(rows[0].action == .check)
        #expect(rows[1].action == nil)
    }

    @Test func anAgentWithoutTheJsonCommandsOffersItsUpdateOnTheWmRow() {
        let rows = ToolRowDisplay.derived(
            doctor: nil, wm: nil, verdict: .agentOlder(target: SemVer(0, 5, 0), preContract: true), cli: "wm"
        )

        #expect(rows[1].value == "older than 0.5.0")
        #expect(rows[1].action == .updateAgent)
        #expect(VersionVerdict.agentOlder(target: SemVer(0, 5, 0), preContract: true).updateAgentTitle == "Update Agent…")
    }

    @Test func anOlderAgentOffersTheUpdate() throws {
        let verdict = VersionVerdict.agentOlder(target: SemVer("0.5.0")!, preContract: false)

        let rows = ToolRowDisplay.derived(doctor: nil, wm: try ToolFixtures.wm(), verdict: verdict, cli: "tether")

        #expect(rows[1].action == .updateAgent)
        #expect(rows[1].status == .missingOptional)
    }

    @Test func aWarningHooksCheckStaysGreyNotRed() throws {
        let warn = try ToolFixtures.doctor {
            $0["ok"] = false
            $0["severity"] = "warn"
            $0["detail"] = "12 of 13"
        }

        let row = ToolRowDisplay.derived(doctor: warn, wm: nil, cli: "tether")[0]

        #expect(row.status == .missingOptional)
    }

    @Test func eachLockExplainsItself() {
        #expect(ToolLock.action("The agent is restarting").help == "The agent is restarting")
        #expect(ToolLock.accessCheck.help == "The cswap access check is running")
        #expect(ToolLock.agentBusy("ctl restart").help == "The agent is busy: ctl restart")
    }

    @Test func aHolderThatIsNotAnInstallIsNotCalledOne() {
        let holder = LockHolder(action: "ctl restart", pid: 7, since: nil)

        #expect(ToolRowDisplay.holderLine(holder, now: utc("2026-11-22T05:11:00Z")) == "The agent is busy: ctl restart")
    }

    @Test func theHolderLineNamesWhoRunsAndSince() throws {
        let holder = try ToolFixtures.report().busy
        let now = utc("2026-11-22T05:11:00Z")

        let line = ToolRowDisplay.holderLine(holder, now: now)

        #expect(line?.hasPrefix("Another install is running: tools run, since ") == true)
        #expect(ToolRowDisplay.holderLine(nil, now: now) == nil)
    }
}
