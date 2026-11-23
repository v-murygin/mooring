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

    @Test func aPreContractAgentRowHasNoAction() {
        let rows = ToolRowDisplay.derived(
            doctor: nil, wm: nil, verdict: .agentOlder(target: SemVer(0, 5, 0), preContract: true), cli: "wm"
        )

        #expect(rows[1].value == "older than 0.5.0")
        #expect(rows[1].status == .missingOptional)
        #expect(rows[1].action == nil)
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

    // MARK: States

    private func progress(
        _ tool: String, _ action: String, lines: [String] = [], result: RunResult? = nil
    ) -> RunProgress {
        var run = RunProgress(
            title: "x", command: .toolsRun(tool: tool, action: action), startedAt: utc("2026-11-22T05:00:00Z")
        )
        lines.forEach { run.append($0) }
        if let result { run.finish(result, at: utc("2026-11-22T05:00:41Z")) }
        return run
    }

    @Test func aToolThatIsCurrentIsUpToDate() throws {
        #expect(ToolRowDisplay.state(try ToolFixtures.tool("claude"), progress: nil) == .upToDate)
    }

    @Test func aToolWithANewerVersionOffersTheUpdate() throws {
        let state = ToolRowDisplay.state(try ToolFixtures.tool("cswap"), progress: nil)

        #expect(state == .updateAvailable(
            line: "Update available: 0.29.0 → 1.2.0", accessibility: "Update available, version 0.29.0 to 1.2.0"
        ))
    }

    @Test func aFailedCheckSaysSoAndKeepsTheAgentsReasonInHelp() throws {
        let state = ToolRowDisplay.state(try ToolFixtures.tool("uv"), progress: nil)

        #expect(state == .checkFailed(help: "Could not check uv: unexpected answer"))
    }

    @Test func aToolWithNoVerdictKeepsItsOldButtons() throws {
        let claude = try ToolFixtures.tool("claude") {
            $0["update"] = NSNull()
            $0["latest"] = NSNull()
        }

        #expect(ToolRowDisplay.state(claude, progress: nil) == .unchecked)
    }

    @Test func aMissingToolSaysWhyOrThatItIsRequiredOrNotInstalled() throws {
        let gh = try ToolFixtures.tool("gh")
        let tmux = try ToolFixtures.tool("tmux") { $0["found"] = false }
        let brew = try ToolFixtures.tool("brew")

        #expect(ToolRowDisplay.state(gh, progress: nil) == .notInstalled(line: "Needs Homebrew"))
        #expect(ToolRowDisplay.state(tmux, progress: nil) == .notInstalled(line: "Required by the agent"))
        #expect(ToolRowDisplay.state(brew, progress: nil) == .notInstalled(line: "Not installed"))
    }

    @Test func aRunningUpdateNamesTheVerbAndTheNewestLine() throws {
        let run = progress("cswap", "update", lines: ["Resolved 4 packages", ""])

        let state = ToolRowDisplay.state(try ToolFixtures.tool("cswap"), progress: run)

        #expect(state == .running(verb: "Updating", line: "Resolved 4 packages", isOutput: true))
        #expect(ToolRowDisplay.state(try ToolFixtures.tool("gh"), progress: progress("gh", "install")) == .running(verb: "Installing", line: "x", isOutput: false))
    }

    @Test func aFinishedRunSaysHowItEnded() throws {
        let cswap = try ToolFixtures.tool("cswap") { $0["version"] = "1.2.0" }
        let done = progress("cswap", "update", result: RunResult(ok: true, exit: 0, message: nil))
        let failed = progress("cswap", "update", result: RunResult(ok: false, exit: 1, message: nil))
        let stopped = progress("cswap", "update", result: RunResult(ok: false, exit: nil, message: nil, stopped: true))
        let refused = progress(
            "cswap", "update",
            result: RunResult(ok: false, exit: nil, message: "Another install is running", refused: true)
        )
        let installed = progress("cswap", "install", result: RunResult(ok: true, exit: 0, message: nil))

        #expect(ToolRowDisplay.state(cswap, progress: done) == .finished(line: "Updated to 1.2.0", end: .done))
        #expect(ToolRowDisplay.state(cswap, progress: failed) == .finished(line: "Update failed (exit 1)", end: .failed(exit: 1)))
        #expect(ToolRowDisplay.state(cswap, progress: stopped) == .finished(line: "Stopped", end: .stopped))
        #expect(ToolRowDisplay.state(cswap, progress: refused) == .finished(line: "Another install is running", end: .refused))
        #expect(ToolRowDisplay.state(cswap, progress: installed) == .finished(line: "Installed 1.2.0", end: .done))
    }

    @Test func theFinishedLineNamesAVersionOnlyOnceTheRescanChangedIt() throws {
        let done = progress("cswap", "update", result: RunResult(ok: true, exit: 0, message: nil))
        let rescanned = try ToolFixtures.tool("cswap") { $0["version"] = "1.2.0" }
        let stale = try ToolFixtures.tool("cswap")

        #expect(ToolRowDisplay.state(stale, progress: done, versionBefore: "0.29.0") == .finished(line: "Updated", end: .done))
        #expect(ToolRowDisplay.state(rescanned, progress: done, versionBefore: "0.29.0") == .finished(line: "Updated to 1.2.0", end: .done))
        let install = progress("gh", "install", result: RunResult(ok: true, exit: 0, message: nil))
        let gh = try ToolFixtures.tool("gh")
        #expect(ToolRowDisplay.state(gh, progress: install, versionBefore: nil) == .finished(line: "Installed", end: .done))
    }

    @Test func aRunThatEndedWithoutAnExitCodeKeepsItsMessage() throws {
        let timeout = progress(
            "uv", "update", result: RunResult(ok: false, exit: nil, message: "uv self update did not finish in 960 s and was stopped")
        )

        let state = ToolRowDisplay.state(try ToolFixtures.tool("uv"), progress: timeout)

        #expect(state == .finished(
            line: "uv self update did not finish in 960 s and was stopped", end: .failed(exit: nil)
        ))
    }

    // MARK: The update line

    @Test func theUpdateLineReadsOldArrowNewAndItsAccessibilityTextSaysTo() throws {
        let line = try #require(ToolRowDisplay.updateLine(try ToolFixtures.tool("cswap") {
            $0["version"] = "2.1.330"
            $0["latest"] = ["version": "2.1.341", "checked_at": "2026-11-22T05:00:00Z", "error": NSNull()]
        }))

        #expect(line.text == "Update available: 2.1.330 → 2.1.341")
        #expect(line.accessibility == "Update available, version 2.1.330 to 2.1.341")
    }

    @Test func thereIsNoUpdateLineWhenNothingIsAvailable() throws {
        #expect(ToolRowDisplay.updateLine(try ToolFixtures.tool("claude")) == nil)
        #expect(ToolRowDisplay.updateLine(try ToolFixtures.tool("uv")) == nil)
        #expect(ToolRowDisplay.updateLine(try ToolFixtures.tool("tmux")) == nil)
    }

    @Test func availableButNotRunnableAddsTheUnavailableReason() throws {
        let claude = try ToolFixtures.tool("claude") {
            $0["version"] = "2.1.330"
            $0["update"] = "available"
            $0["latest"] = ["version": "2.1.341", "checked_at": "2026-11-22T05:00:00Z", "error": NSNull()]
            var actions = $0["actions"] as! [[String: Any]]
            actions[0]["runnable"] = false
            actions[0]["unavailable"] = "it was not installed by the Claude Code installer"
            $0["actions"] = actions
        }

        let state = ToolRowDisplay.state(claude, progress: nil)

        #expect(state == .updateAvailable(
            line: "Update available: 2.1.330 → 2.1.341 - it was not installed by the Claude Code installer",
            accessibility: "Update available, version 2.1.330 to 2.1.341, it was not installed by the Claude Code installer"
        ))
    }

    // MARK: Buttons

    @Test func noUpdateButtonWhenCurrentUnknownOrNotRunnable() throws {
        let current = try ToolFixtures.tool("claude")
        let unknown = try ToolFixtures.tool("uv")
        let blocked = try ToolFixtures.tool("cswap") {
            var actions = $0["actions"] as! [[String: Any]]
            actions[0]["runnable"] = false
            $0["actions"] = actions
        }

        #expect(ToolRowDisplay.actions(current).isEmpty)
        #expect(ToolRowDisplay.actions(unknown).isEmpty)
        #expect(ToolRowDisplay.actions(blocked).map(\.id) == ["check"])
    }

    @Test func anAvailableUpdateKeepsItsButtonBesideTheOthers() throws {
        #expect(ToolRowDisplay.actions(try ToolFixtures.tool("cswap")).map(\.id) == ["update", "check"])
    }

    @Test func aToolWithNoVerdictKeepsEveryNonCopyButton() throws {
        let claude = try ToolFixtures.tool("claude") {
            $0["update"] = NSNull()
            $0["latest"] = NSNull()
        }

        #expect(ToolRowDisplay.actions(claude).map(\.id) == ["update"])
    }

    @Test func aMissingToolKeepsItsInstallButton() throws {
        #expect(ToolRowDisplay.actions(try ToolFixtures.tool("gh")).map(\.id) == ["install"])
    }

    @Test func tmuxUpdateIsDisabledWhileSessionsAreLive() throws {
        let tmux = try ToolFixtures.tool("tmux") {
            $0["update"] = "available"
            $0["managed_by"] = "brew"
            $0["actions"] = [[
                "id": "update", "label": "Update", "kind": "run", "runnable": true,
                "display": "brew upgrade tmux", "downloads": NSNull(), "vendor": "Homebrew",
                "site": NSNull(), "unavailable": NSNull(),
            ]]
        }
        let update = ToolFixtures.action(tmux, "update")

        let live = ToolRowDisplay.button(update, tool: "tmux", lock: nil, sessionsLive: 2)
        let quiet = ToolRowDisplay.button(update, tool: "tmux", lock: nil, sessionsLive: 0)
        let other = ToolRowDisplay.button(update, tool: "uv", lock: nil, sessionsLive: 2)

        #expect(!live.enabled)
        #expect(live.help == "Update tmux when no session runs: the running tmux server keeps its old version, and a newer client may not reach it")
        #expect(quiet.enabled)
        #expect(other.enabled)
    }

    // MARK: Compact rows and the footer

    @Test func compactToolsSayHowTheyUpdate() throws {
        #expect(ToolRowDisplay.compactNote(try ToolFixtures.tool("git")) == "Part of macOS - updates with Software Update")
        let brew = try ToolFixtures.tool("brew") { $0["found"] = true }
        #expect(ToolRowDisplay.compactNote(brew) == "Updates itself when it installs or upgrades")
    }

    @Test func theFooterSaysWhenTheVersionsWereLastCheckedInTheAppsOneClock() {
        let utc = TimeZone(identifier: "UTC")!
        let checked = Date(timeIntervalSince1970: 1_795_344_120)
        let sameDay = checked.addingTimeInterval(3_600)
        let nextDay = checked.addingTimeInterval(86_400)

        #expect(ToolRowDisplay.updatesFooter(checkedAt: checked, supported: true, now: sameDay, timeZone: utc) == "Checked for updates at 10:42")
        #expect(ToolRowDisplay.updatesFooter(checkedAt: checked, supported: true, now: nextDay, timeZone: utc) == "Checked for updates at Nov 22, 10:42")
        #expect(ToolRowDisplay.updatesFooter(checkedAt: nil, supported: true, now: sameDay, timeZone: utc) == "Not checked for updates yet")
        #expect(ToolRowDisplay.updatesFooter(checkedAt: nil, supported: false, now: sameDay, timeZone: utc) == "Update the agent to see which tools have updates")
    }
}
