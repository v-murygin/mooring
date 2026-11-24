import Foundation
import Testing
@testable import WMKit

/// A clock the test moves by hand.
@MainActor
final class TestClock {
    var now: Date

    init(_ now: Date) {
        self.now = now
    }
}

@MainActor
struct StatusStoreTests {
    private let home = URL(fileURLWithPath: "/Users/owner", isDirectory: true)
    private let state = TempFolder()
    private let clock = TestClock(utc("2026-11-22T05:01:14Z"))

    private func store(_ fake: FakeWm?, alive: @escaping (Int) -> Bool = { _ in true }) -> StatusStore {
        let client = fake.map { WmClient(wm: $0.url, home: home, user: "owner", sshAuthSock: nil) }
        let clock = clock
        return StatusStore(stateDir: state.url, client: client, now: { clock.now }, isAlive: alive)
    }

    /// A `wm` that answers `status` with the contract's example, edited by `edit`, and
    /// `ctl` with the contract's ctl answer.
    private func statusWm(_ edit: (inout [String: Any]) -> Void = { _ in }) throws -> FakeWm {
        let fake = try FakeWm("""
            case "$1" in
              status) cat "$DIR/status.json" ;;
              ctl) cat "$DIR/ctl.json" ;;
              *) echo 'usage: wm <command>' >&2; exit 2 ;;
            esac
            """)
        var status = try ContractFiles.object("wm-status-v1.json")
        edit(&status)
        try fake.answer(String(decoding: ContractFiles.json(status), as: UTF8.self), as: "status.json")
        try fake.answer(ContractFiles.text("wm-ctl-v1.json"), as: "ctl.json")
        return fake
    }

    private func writeStatusFile(_ edit: (inout [String: Any]) -> Void = { _ in }) throws {
        var object = try ContractFiles.object("status-v1.json")
        edit(&object)
        let temp = state.file(".status.json.1234.tmp")
        try ContractFiles.json(object).write(to: temp)
        #expect(rename(temp.path, state.file("status.json").path) == 0)
    }

    @Test func cliNameFollowsTheClientsFile() throws {
        let fake = try statusWm()
        let tether = WmClient(
            wm: URL(fileURLWithPath: "/Users/owner/.local/bin/tether"), home: home, user: "owner", sshAuthSock: nil
        )

        #expect(store(fake).cliName == "wm")
        #expect(StatusStore(stateDir: state.url, client: tether, isAlive: { _ in true }).cliName == "tether")
        #expect(store(nil).cliName == "tether")
    }

    @Test func cliNameIsTetherOnceTheWmFileIsGone() async throws {
        let fake = try statusWm()
        let store = store(fake)
        #expect(store.cliName == "wm")
        try FileManager.default.removeItem(at: fake.url)

        await store.refresh()

        #expect(store.availability == .missing)
        #expect(store.cliName == "tether")
    }

    @Test func anAtomicRenameInIsPickedUpThroughTheDirectoryWatch() async throws {
        let fake = try statusWm()
        let store = store(fake)
        store.start()
        defer { store.stop() }
        #expect(await eventually { store.wm != nil })
        #expect(store.agent == nil)
        #expect(store.agentFile == .missing)

        try writeStatusFile()

        // Closed, the store reads the files every 30 s: only the watch can be this quick.
        #expect(await eventually(timeout: .seconds(2)) { store.agent != nil })
        #expect(store.agent?.pid == 4321)
        #expect(store.agentFile == .fresh)
    }

    @Test func aStopFromElsewhereRemovesTheFileAndWmStatusIsAskedAtOnce() async throws {
        let fake = try statusWm()
        let store = store(fake)
        try writeStatusFile()
        store.start()
        defer { store.stop() }
        #expect(await eventually { store.wm?.jobs.agent.running == true && store.agentFile == .fresh })
        var stopped = try ContractFiles.object("wm-status-v1.json")
        var jobs = stopped["jobs"] as! [String: Any]
        var agent = jobs["agent"] as! [String: Any]
        agent.merge(["running": false, "loaded": false, "enabled": false, "pid": NSNull()]) { $1 }
        jobs["agent"] = agent
        stopped["jobs"] = jobs
        stopped["agent"] = NSNull()
        try fake.answer(String(decoding: ContractFiles.json(stopped), as: UTF8.self), as: "status.json")

        try FileManager.default.removeItem(at: state.file("status.json"))

        #expect(await eventually(timeout: .seconds(2)) { store.agentFile == .stopped })
        #expect(store.agentFileMissingSince == nil)
    }

    @Test func aStaleFileIsOlderThan30Seconds() throws {
        var alive = true
        let store = store(nil, alive: { _ in alive })
        try writeStatusFile()

        clock.now = utc("2026-11-22T05:01:42Z")
        store.readFiles()
        #expect(store.agentFile == .fresh)

        clock.now = utc("2026-11-22T05:01:43Z")
        store.readFiles()
        #expect(store.agentFile == .stale(seconds: 31))
        #expect(RefreshCadence.staleAfterSeconds == 30)

        alive = false
        store.readFiles()
        #expect(store.agentFile == .stopped)
        #expect(store.agent?.pid == 4321)
    }

    @Test func aMissingFilePlusAStoppedJobIsStoppedNotStale() async throws {
        let stoppedWm = try statusWm { status in
            var jobs = status["jobs"] as! [String: Any]
            var agent = jobs["agent"] as! [String: Any]
            agent["running"] = false
            agent["pid"] = NSNull()
            agent["enabled"] = false
            jobs["agent"] = agent
            status["jobs"] = jobs
            status["agent"] = NSNull()
        }
        let stopped = store(stoppedWm)
        await stopped.refresh()
        #expect(stopped.agentFile == .stopped)
        #expect(stopped.agent == nil)

        let runningWm = try statusWm()
        let running = store(runningWm)
        await running.refresh()
        #expect(running.agentFile == .missing)
    }

    @Test func availabilityFollowsTheWmAnswers() async throws {
        let fake = try statusWm()
        let store = store(fake)
        #expect(store.availability == .unknown)

        await store.refresh()
        #expect(store.availability == .ready)
        #expect(store.wm?.wmVersion == "0.5.0")

        try fake.write("echo 'usage: wm <command>' >&2\nexit 2")
        await store.refresh()
        #expect(store.availability == .preContract)
        #expect(store.wm == nil)

        try fake.write(#"echo '{"v": 2, "ok": true, "renamed": true}'"#)
        await store.refresh()
        #expect(store.availability == .newerContract)

        try fake.write("sleep 0.2")
        await store.refresh()
        #expect(store.availability == .newerContract)
        #expect(store.wmProblem != nil)

        try FileManager.default.removeItem(at: fake.url)
        await store.refresh()
        #expect(store.availability == .missing)

        let without = self.store(nil)
        await without.refresh()
        #expect(without.availability == .missing)
    }

    @Test func aV2StatusFileMeansANewerContract() async throws {
        let fake = try statusWm()
        let store = store(fake)
        await store.refresh()
        try writeStatusFile { $0 = ["v": 2, "written_at": "2026-11-22T05:01:12Z"] }

        store.readFiles()

        #expect(store.agentFile == .newerContract)
        #expect(store.availability == .newerContract)
    }

    @Test func refreshAfterACtlAction() async throws {
        let fake = try statusWm()
        let store = store(fake)

        let outcome = await store.ctl(.restart)

        guard case .ok(let answer) = outcome.reply(CtlAnswer.self) else {
            Issue.record("expected the ctl answer, got \(outcome)")
            return
        }
        #expect(answer.action == "restart")
        #expect(fake.calls() == ["ctl|restart|--json|", "status|--json|"])
        #expect(store.wm != nil)
        #expect(store.lastOwnerAction == clock.now)
        #expect(store.ctlRunning == nil)
    }

    @Test func theLastReadingStaysWhileARefreshRuns() async throws {
        let fake = try statusWm()
        let store = store(fake)
        try writeStatusFile()
        await store.refresh()
        #expect(store.wm?.wmVersion == "0.5.0")

        var newer = try ContractFiles.object("wm-status-v1.json")
        newer["wm_version"] = "0.5.1"
        try fake.answer(String(decoding: ContractFiles.json(newer), as: UTF8.self), as: "status.json")
        try fake.write("sleep 0.6\ncat \"$DIR/status.json\"")

        let refresh = Task { await store.refresh() }
        #expect(await eventually { store.refreshing })
        #expect(store.wm?.wmVersion == "0.5.0")
        #expect(store.agent?.pid == 4321)
        await refresh.value

        #expect(!store.refreshing)
        #expect(store.wm?.wmVersion == "0.5.1")
    }

    @Test func openingTheMenuRefreshesAndSpeedsUpTheCadence() async throws {
        let fake = try statusWm()
        let store = store(fake)
        #expect(!store.visible)

        store.menuOpen = true

        #expect(store.visible)
        #expect(await eventually { store.wm != nil })
        #expect(fake.calls() == ["status|--json|"])
        store.stop()
    }

    @Test func aWmStatusLaunchdDidNotAnswerIsReady() async throws {
        let unknown = try ContractFiles.object("wm-status-unknown-v1.json")
        let fake = try statusWm { $0["jobs"] = unknown["jobs"] }
        let store = store(fake)

        await store.refresh()

        #expect(store.availability == .ready)
        #expect(store.wm?.jobs.agent.loaded == nil && store.wm?.jobs.agent.enabled == nil)
    }

    @Test func aWmStatusWithoutAPlistIsReady() async throws {
        let fake = try statusWm { status in
            var jobs = status["jobs"] as! [String: Any]
            jobs["watchdog"] = [
                "label": "com.murygin.workflow-murygin.watchdog", "plist": false, "plist_current": NSNull(),
                "loaded": false, "running": false, "pid": NSNull(), "enabled": true,
            ]
            status["jobs"] = jobs
        }
        let store = store(fake)

        await store.refresh()

        #expect(store.availability == .ready)
        #expect(store.wm?.jobs.watchdog.plist == false)
        #expect(store.wm?.jobs.watchdog.plistCurrent == nil)
    }

    @Test func aRefreshAfterAnActionStartsAFreshStatusCall() async throws {
        // A status call reads the job before it waits, as wm reads launchd before pmset; the
        // one that started before the stop is the slower one, so it lands last. It waits for
        // the test's `release` file, so no timing decides the order.
        let fake = try FakeWm("""
            case "$1" in
              status)
                if [ -f "$DIR/stopped" ]; then cat "$DIR/stopped.json"
                else while [ ! -f "$DIR/release" ]; do sleep 0.02; done; cat "$DIR/running.json"; fi ;;
              ctl) touch "$DIR/stopped"; cat "$DIR/ctl.json" ;;
            esac
            """)
        try fake.answer(ContractFiles.text("wm-status-v1.json"), as: "running.json")
        var stopped = try ContractFiles.object("wm-status-v1.json")
        var jobs = stopped["jobs"] as! [String: Any]
        var agent = jobs["agent"] as! [String: Any]
        agent["running"] = false
        agent["pid"] = NSNull()
        agent["enabled"] = false
        jobs["agent"] = agent
        stopped["jobs"] = jobs
        try fake.answer(String(decoding: ContractFiles.json(stopped), as: UTF8.self), as: "stopped.json")
        try fake.answer(#"{"v": 1, "ok": true, "action": "stop", "detail": "bootout: rc=0"}"#, as: "ctl.json")
        let store = store(fake)

        let early = Task { await store.refresh() }
        #expect(await eventually { fake.calls().count == 1 })
        _ = await store.ctl(.stop)
        #expect(store.wm?.jobs.agent.enabled == false)
        FileManager.default.createFile(atPath: fake.folder.file("release").path, contents: nil)
        await early.value

        #expect(fake.calls() == ["status|--json|", "ctl|stop|--json|", "status|--json|"])
        #expect(store.wm?.jobs.agent.enabled == false)
        #expect(store.wm?.jobs.agent.running == false)
    }

    @Test func anAgentWithoutTheJsonCommandsIsAskedForNothingButItsStatus() async throws {
        let fake = try FakeWm("echo 'usage: wm <command>' >&2\nexit 2")
        let status = store(fake)
        await status.refresh()
        #expect(status.availability == .preContract)
        let doctor = DoctorStore(status: status)
        let tools = ToolsStore(status: status)
        let config = ConfigStore(status: status)

        await doctor.run()
        await tools.load()
        await config.load()
        await tools.checkCswap()

        let said = "This agent is older than the app and has no JSON commands - update it from the panel's Watchdog section"
        #expect(doctor.problem == said)
        #expect(tools.problem == said)
        #expect(config.problem == said)
        #expect(tools.cswapCheck == .refused(said))
        #expect(fake.calls() == ["status|--json|"])
    }


    /// A wm that answers status, tools, doctor and config from the contract's examples, until
    /// `status.json` beside it is replaced.
    private func contractWm() throws -> FakeWm {
        let fake = try FakeWm("""
            case "$1 $2" in
              "status --json") cat "$DIR/status.json"; exit $(cat "$DIR/status.exit" 2>/dev/null || echo 0) ;;
              "tools --json") cat "$DIR/tools.json" ;;
              "doctor --json") cat "$DIR/doctor.json" ;;
              "config get") cat "$DIR/config.json" ;;
            esac
            """)
        try fake.answer(ContractFiles.text("wm-status-v1.json"), as: "status.json")
        try fake.answer(ContractFiles.text("wm-tools-v1.json"), as: "tools.json")
        try fake.answer(ContractFiles.text("wm-doctor-v1.json"), as: "doctor.json")
        try fake.answer(ContractFiles.text("wm-config-v1.json"), as: "config.json")
        return fake
    }

    @Test(arguments: [
        ("newer", "This agent is newer than the app - update the app"),
        ("older", "This agent is older than the app and has no JSON commands - update it from the panel's Watchdog section"),
    ])
    func anAgentThatChangesContractWhileTheAppRunsKeepsNoStaleControls(change: String, said: String) async throws {
        let fake = try contractWm()
        let status = store(fake)
        let tools = ToolsStore(status: status)
        let doctor = DoctorStore(status: status)
        let config = ConfigStore(status: status)
        await status.refresh()
        await tools.load()
        await doctor.run()
        await config.load()
        #expect(status.availability == .ready)
        #expect(tools.report != nil && doctor.report != nil && config.config != nil)

        if change == "newer" {
            try fake.answer(#"{"v": 2, "ok": true, "renamed": true}"#, as: "status.json")
        } else {
            try fake.write("echo 'usage: wm <command>' >&2\nexit 2")
        }
        await status.refresh()

        #expect(tools.report == nil)
        #expect(doctor.report == nil)
        #expect(doctor.errorCount == 0)
        #expect(config.config == nil)
        #expect(tools.problem == said)
        #expect(doctor.problem == said)
        #expect(config.problem == said)
        let calls = fake.calls().count
        await tools.checkCswap()
        #expect(tools.cswapCheck == .refused(said))
        #expect(fake.calls().count == calls)
    }

}
