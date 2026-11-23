import Foundation
import Testing
import WMKit

struct AgentActionsTests {
    private func decode<T: Decodable>(_ type: T.Type, _ name: String, _ edit: (inout [String: Any]) -> Void) throws -> T {
        var object = try ContractFiles.object(name)
        edit(&object)
        return try ContractDecoder.make().decode(T.self, from: ContractFiles.json(object))
    }

    private func wm(_ edit: (inout [String: Any]) -> Void = { _ in }) throws -> WmStatus {
        try decode(WmStatus.self, "wm-status-v1.json", edit)
    }

    private func agent(_ edit: (inout [String: Any]) -> Void = { _ in }) throws -> AgentStatus {
        try decode(AgentStatus.self, "status-v1.json", edit)
    }

    private func job(_ which: String, _ key: String, _ value: Any) -> (inout [String: Any]) -> Void {
        { object in
            var jobs = object["jobs"] as! [String: [String: Any]]
            jobs[which]?[key] = value
            object["jobs"] = jobs
        }
    }

    @Test func runTheAgentOffAsksWithTheStopText() {
        guard case .confirm(let confirm) = AgentActions.setRunning(false) else {
            Issue.record("turning the agent off must ask first")
            return
        }
        #expect(confirm.title == "Stop the agent?")
        #expect(
            confirm.message == "Sessions keep running in tmux, but the panel and Telegram lose them until you "
                + "start it again here, in the panel or in Telegram."
        )
        #expect(confirm.button == "Stop")
        #expect(confirm.action == .stop)
        #expect(AgentActions.setRunning(true) == .run(.start))
    }

    @Test func restartAsksOnlyWhileSessionsAreLive() throws {
        let live = try agent()
        guard case .confirm(let confirm) = AgentActions.restart(agent: live) else {
            Issue.record("a restart with a live session must ask first")
            return
        }
        #expect(confirm.title == "Restart the agent?")
        #expect(confirm.message == "Sessions keep running; the panel reconnects in a few seconds.")
        #expect(confirm.action == .restart)

        let idle = try agent { $0["sessions_live"] = 0 }
        #expect(AgentActions.restart(agent: idle) == .run(.restart))
        #expect(AgentActions.restart(agent: nil) == .run(.restart))
    }

    @Test func theToggleIsOnOnlyWhenEnabledAndLoaded() throws {
        #expect(AgentActions.runState(try wm().jobs.agent) == .on)
        #expect(AgentActions.runState(try wm(job("agent", "enabled", false)).jobs.agent) == .off)
        #expect(AgentActions.runState(try wm(job("agent", "loaded", false)).jobs.agent) == .off)
    }

    @Test func aJobLaunchdDidNotDescribeIsUnknownNotStopped() throws {
        let unknown = try decode(WmStatus.self, "wm-status-unknown-v1.json") { _ in }
        #expect(AgentActions.runState(unknown.jobs.agent) == .unknown)
        #expect(AgentActions.runState(try wm(job("agent", "enabled", NSNull())).jobs.agent) == .unknown)
        #expect(AgentActions.runState(nil) == .unknown)
        // A job the owner disabled is off, whatever launchd says about loading it.
        let disabled = try wm {
            job("agent", "enabled", false)(&$0)
            job("agent", "loaded", NSNull())(&$0)
        }
        #expect(AgentActions.runState(disabled.jobs.agent) == .off)
    }

    @Test func installWatchdogWhenItsPlistIsMissing() throws {
        let missing = try wm(job("watchdog", "plist", false))
        #expect(AgentActions.installWatchdog(missing) == .install(watchdog: true))
        #expect(AgentActions.installWatchdog(try wm()) == nil)
        #expect(AgentActions.installWatchdog(nil) == nil)
        #expect(
            AgentActions.watchdogMissing
                == "Without the watchdog, the panel cannot start, restart or update this Mac's agent."
        )
    }

    @Test func repairRunsInstallWithWatchdogOnlyWhenTheWatchdogPlistExists() throws {
        #expect(AgentActions.repair(try wm()) == .install(watchdog: true))
        #expect(AgentActions.repair(try wm(job("watchdog", "plist", false))) == .install(watchdog: false))
        #expect(AgentActions.repair(nil) == .install(watchdog: false))
    }

    @Test func aRootsChangeShowsRestartTheAgentToUseTheNewFolders() throws {
        let set = try ContractDecoder.make().decode(ConfigSetAnswer.self, from: ContractFiles.data("wm-config-set-v1.json"))
        let running = try agent()
        let current = try wm { $0["restart_needed"] = false }

        #expect(AgentActions.rootsNeedRestart(wm: current, agent: running, lastSet: set))
        #expect(AgentActions.rootsRestartNote == "Restart the agent to use the new folders")

        // Once the agent runs with the new folders, the note goes.
        let restarted = try agent { $0["roots"] = ["/Users/owner/Development", "/Users/owner/Documents/code"] }
        #expect(!AgentActions.rootsNeedRestart(wm: current, agent: restarted, lastSet: set))
        #expect(!AgentActions.rootsNeedRestart(wm: current, agent: running, lastSet: nil))
    }

    @Test func aRestartNeededWithTheSameVersionIsTheFolders() throws {
        let running = try agent()
        let foldersChanged = try wm { $0["restart_needed"] = true }
        #expect(AgentActions.rootsNeedRestart(wm: foldersChanged, agent: running, lastSet: nil))

        let newerOnDisk = try wm {
            $0["restart_needed"] = true
            $0["wm_version"] = "0.5.1"
        }
        #expect(!AgentActions.rootsNeedRestart(wm: newerOnDisk, agent: running, lastSet: nil))
    }

    @Test func restartToRunTheVersionOnDisk() throws {
        let running = try agent()
        let newerOnDisk = try wm {
            $0["restart_needed"] = true
            $0["wm_version"] = "0.5.1"
        }
        let actions = AgentActions.versionActions(
            app: SemVer(0, 5, 1), agent: running, wm: newerOnDisk, availability: .ready
        )
        #expect(actions.restartToRun == SemVer(0, 5, 1))
        #expect(actions.restartToRunTitle == "Restart to Run 0.5.1")
        // The version on disk is already the app's: a restart is all it takes.
        #expect(actions.update == nil)
    }

    @Test func updateAgentToTheAppVersionWhenTheAgentIsOlder() throws {
        let actions = AgentActions.versionActions(
            app: SemVer(0, 6, 0), agent: try agent(), wm: try wm(), availability: .ready
        )
        #expect(actions.update == AgentUpdate(target: SemVer(0, 6, 0)))
        #expect(actions.update?.title == "Update Agent to v0.6.0")
        #expect(actions.restartToRun == nil)

        let same = AgentActions.versionActions(app: SemVer(0, 5, 0), agent: try agent(), wm: try wm(), availability: .ready)
        #expect(same.update == nil && same.restartToRun == nil)
    }

    @Test func aPreContractAgentGetsNoUpdate() {
        let old = AgentActions.versionActions(app: SemVer(0, 5, 0), agent: nil, wm: nil, availability: .preContract)
        #expect(old.update == nil)
        #expect(old.restartToRun == nil)
    }

    @Test func launchdUnansweredOffersTryAgainNeverStart() {
        let unanswered = WmFailure(code: "launchd_unanswered", message: "launchctl did not answer in time; nothing more was done")
        #expect(AgentActions.followUp(unanswered, after: .stop) == .tryAgain(.stop))
        #expect(AgentActions.followUp(unanswered, after: .restart) == .tryAgain(.restart))

        let notLoaded = WmFailure(code: "not_loaded", message: "The agent is not loaded - use Start")
        #expect(AgentActions.followUp(notLoaded, after: .restart) == .start)

        let blocked = WmFailure(code: "background_disabled", message: "macOS blocks this background item")
        #expect(AgentActions.followUp(blocked, after: .start) == .openLoginItems)

        let busy = WmFailure(code: "busy", message: "Another wm action is running: ctl start since 10:42")
        #expect(AgentActions.followUp(busy, after: .start) == nil)
    }

    @Test func aNewerContractAgentStillGetsStartAndStop() throws {
        #expect(AgentActions.runControls(availability: .newerContract, run: AgentActions.runState(nil)) == .startStop)
        #expect(AgentActions.runControls(availability: .newerContract, run: AgentActions.runState(try wm().jobs.agent)) == .startStop)
        #expect(AgentActions.runControls(availability: .ready, run: AgentActions.runState(try wm().jobs.agent)) == .toggle(.on))
        #expect(AgentActions.runControls(availability: .ready, run: AgentActions.runState(nil)) == .toggle(.unknown))
        // wm ctl stays stable: the runner lets exactly these through for a newer agent.
        for action in [CtlAction.start, .stop, .restart] {
            #expect(VersionCheck.allows(.ctl(action), availability: .newerContract))
        }
    }

    @Test func doctorRunsAgainAfterARepairOrAnInstall() throws {
        let ran = RunResult(ok: true, exit: 0, message: nil)
        #expect(AgentActions.rerunsDoctor(after: AgentActions.repair(try wm()), result: ran))
        #expect(AgentActions.rerunsDoctor(after: AgentActions.repair(nil), result: ran))
        #expect(AgentActions.rerunsDoctor(after: .install(watchdog: true), result: RunResult(ok: false, exit: 1, message: nil)))
        #expect(!AgentActions.rerunsDoctor(after: .ctl(.update(tag: "v0.6.0")), result: ran))
        #expect(!AgentActions.rerunsDoctor(after: .toolsRun(tool: "claude", action: "update"), result: ran))
    }

    @Test func aRefusedRepairRunsNoDoctor() {
        let refused = RunResult(ok: false, exit: nil, message: BusyReason.cswapCheck, refused: true)

        #expect(!AgentActions.rerunsDoctor(after: .install(watchdog: true), result: refused))
        #expect(!AgentActions.rerunsDoctor(after: .install(watchdog: true), result: nil))
    }

    @Test func launchdSilentForWmReadsTheWatchdogsLastPass() throws {
        let silent = try wm { object in
            var jobs = object["jobs"] as! [String: [String: Any]]
            for key in ["loaded", "running", "pid", "enabled"] { jobs["agent"]?[key] = NSNull() }
            object["jobs"] = jobs
        }
        func watchdog(loaded: Bool?) throws -> WatchdogStatus {
            try decode(WatchdogStatus.self, "watchdog-v1.json") { object in
                var agent = object["agent"] as! [String: Any]
                agent["loaded"] = loaded ?? NSNull()
                agent["enabled"] = loaded == nil ? NSNull() : true
                object["agent"] = agent
            }
        }

        // The example watchdog file was written at 05:01:10; it is stale 60 s later.
        let fresh = utc("2026-11-22T05:02:10Z")
        let stale = utc("2026-11-22T05:02:11Z")
        #expect(AgentActions.runState(wm: silent, watchdog: try watchdog(loaded: true), now: fresh) == .on)
        #expect(AgentActions.runState(wm: silent, watchdog: try watchdog(loaded: true), now: stale) == .unknown)
        #expect(AgentActions.runState(wm: silent, watchdog: try watchdog(loaded: false), now: fresh) == .off)
        #expect(AgentActions.runState(wm: silent, watchdog: try watchdog(loaded: nil), now: fresh) == .unknown)
        #expect(AgentActions.runState(wm: silent, watchdog: nil, now: fresh) == .unknown)
        // wm's own answer wins over the watchdog's older one.
        #expect(AgentActions.runState(wm: try wm(), watchdog: try watchdog(loaded: false), now: fresh) == .on)
        #expect(AgentActions.runControls(availability: .ready, run: .unknown) == .toggle(.unknown))
        #expect(AgentActions.runControls(availability: .newerContract, run: .unknown) == .startStop)
    }

    @Test func eachDoneActionHasItsWord() {
        #expect(AgentActions.done(.start) == "Started")
        #expect(AgentActions.done(.stop) == "Stopped")
        #expect(AgentActions.done(.restart) == "Restarted")
    }
    @Test func backgroundDisabledReadsTheBlockedTextWithOpenLoginItems() {
        let blocked = WmFailure(
            code: "background_disabled",
            message: "macOS blocks this background item: turn on Tether in System Settings > General > Login Items & Extensions"
        )

        #expect(AgentActions.failureText(blocked) == "macOS blocks Tether's background items: turn Tether on in "
            + "System Settings > General > Login Items & Extensions")
        #expect(AgentActions.followUp(blocked, after: .start) == .openLoginItems)
        let busy = WmFailure(code: "busy", message: "Another tether action is running")
        #expect(AgentActions.failureText(busy) == "Another tether action is running")
    }

    @Test func thePidLineNamesTheLauncherWhenTheAgentRunsThroughIt() throws {
        let throughLauncher = try agent { $0["pid"] = 4321; $0["launcher_pid"] = 4320 }

        #expect(AgentActions.pidText(launchd: 4320, agent: throughLauncher)
            == "pid 4321 (through Tether's launcher, pid 4320)")
        // Without a launcher, or with a file from an earlier start, launchd's pid alone.
        #expect(AgentActions.pidText(launchd: 4321, agent: try agent()) == "pid 4321")
        #expect(AgentActions.pidText(launchd: 5000, agent: throughLauncher) == "pid 5000")
        #expect(AgentActions.pidText(launchd: nil, agent: try agent()) == nil)
    }

    @Test func successIsProgramLauncherAndOurPathForEveryPresentJob() throws {
        let own = URL(fileURLWithPath: "/Applications/Tether.app/Contents/MacOS/agent-launcher")
        let other = URL(fileURLWithPath: "/Users/owner/Applications/Tether.app/Contents/MacOS/agent-launcher")
        let wmShape: (inout [String: Any]) -> Void = { object in
            var jobs = object["jobs"] as! [String: [String: Any]]
            for key in ["agent", "watchdog"] {
                jobs[key]?["program"] = "wm"
                jobs[key]?["launcher"] = NSNull()
            }
            object["jobs"] = jobs
        }

        #expect(LauncherEligibility.switched(try wm().jobs, to: .use(own)))
        #expect(!LauncherEligibility.switched(try wm().jobs, to: .use(other)))
        #expect(!LauncherEligibility.switched(try wm(job("watchdog", "program", "wm")).jobs, to: .use(own)))
        // A job without a plist is not part of it.
        let noWatchdog = try wm { object in
            self.job("watchdog", "plist", false)(&object)
            self.job("watchdog", "program", NSNull())(&object)
        }
        #expect(LauncherEligibility.switched(noWatchdog.jobs, to: .use(own)))
        #expect(LauncherEligibility.switched(try wm(wmShape).jobs, to: .noLauncher))
        #expect(!LauncherEligibility.switched(try wm().jobs, to: .noLauncher))
        #expect(!LauncherEligibility.switched(nil, to: .use(own)))
        #expect(LoginItemsText.notSwitched(.toLauncher) == "The agent does not start through this copy of Tether yet.")
        #expect(LoginItemsText.notSwitched(.toWm) == "The agent still starts through Tether.")
    }
}
