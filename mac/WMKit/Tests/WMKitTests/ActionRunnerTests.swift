import Foundation
import Testing
@testable import WMKit

@MainActor
@Suite(.timeLimit(.minutes(1)))
struct ActionRunnerTests {
    private let home = URL(fileURLWithPath: "/Users/owner", isDirectory: true)
    private let state = TempFolder()

    /// A runner over a fake wm. A short time-out keeps a broken stop from hanging the run.
    private func runner(_ fake: FakeWm) -> (ActionRunner, StatusStore) {
        let client = WmClient(
            wm: fake.url, home: home, user: "owner", sshAuthSock: nil, timeout: { _ in .seconds(8) }
        )
        let status = StatusStore(stateDir: state.url, client: client, isAlive: { _ in true })
        return (ActionRunner(status: status), status)
    }

    /// A wm whose `install` runs `body`; every other call prints nothing useful.
    private func installWm(_ body: String) throws -> FakeWm {
        try FakeWm("""
            case "$1" in
              install) \(body) ;;
              *) echo '{}' ;;
            esac
            """)
    }

    private func installs(_ fake: FakeWm) -> Int {
        fake.calls().filter { $0.hasPrefix("install|") }.count
    }

    @Test func oneActionAtATime() async throws {
        let fake = try installWm("sleep 1; echo installed")
        let (runner, _) = runner(fake)
        #expect(!runner.isBusy)

        let first = Task { await runner.run(.install(watchdog: true), title: "Install") }
        #expect(await eventually { runner.isBusy })
        #expect(runner.running?.command == .install(watchdog: true))
        #expect(runner.running?.title == "Install")

        let result = await first.value
        #expect(result.ok)
        #expect(!runner.isBusy)
        #expect(runner.shown?.title == "Install")
        #expect(runner.endedAt != nil)
        #expect(runner.lines == ["installed"])

        let second = await runner.run(.install(watchdog: false), title: "Install again")
        #expect(second.ok)
        #expect(installs(fake) == 2)
    }

    @Test func aBusyRunnerRefusesASecondRunNamingTheRunOnItsWay() async throws {
        let fake = try installWm("sleep 1; echo first")
        let (runner, _) = runner(fake)
        let first = Task { await runner.run(.install(watchdog: true), title: "First") }
        #expect(await eventually { installs(fake) == 1 })

        let refused = await runner.run(.toolsRun(tool: "tmux", action: "update"), title: "Second")

        #expect(refused == RunResult(ok: false, exit: nil, message: "An install of the agent is running", refused: true))
        #expect(refused.line == "An install of the agent is running")
        #expect(runner.running?.title == "First")
        _ = await first.value
        #expect(fake.calls().filter { $0.hasPrefix("tools|") }.isEmpty)
        #expect(runner.lines == ["first"])
    }

    @Test func linesKeepTheLast200() async throws {
        let fake = try installWm("i=1; while [ $i -le 250 ]; do echo \"line $i\"; i=$((i+1)); done")
        let (runner, _) = runner(fake)

        await runner.run(.install(watchdog: true), title: "Install")

        #expect(runner.lines.count == 200)
        #expect(runner.lines.first == "line 51")
        #expect(runner.lines.last == "line 250")
    }

    @Test func stopCancelsThroughTheClient() async throws {
        let fake = try installWm("echo started; sleep 30")
        let (runner, _) = runner(fake)
        let run = Task { await runner.run(.install(watchdog: true), title: "Install") }
        #expect(await eventually { runner.lines == ["started"] })
        #expect(runner.canStop)

        runner.stop()
        let result = await run.value

        #expect(result == RunResult(ok: false, exit: nil, message: "Stopped by you"))
        #expect(runner.result == result)
        #expect(!runner.isBusy)
    }

    @Test func theResultLineCarriesTheExitCode() async throws {
        let fake = try installWm("echo 'Run wm pair first'; exit 3")
        let (runner, _) = runner(fake)

        let failed = await runner.run(.install(watchdog: true), title: "Install")

        #expect(failed.exit == 3)
        #expect(failed.line == "Failed (exit 3)")
        #expect(RunResult(ok: true, exit: 0, message: nil).line == "Finished (exit 0)")
    }

    @Test func aToolRunEndsWithItsDoneLine() async throws {
        let fake = try FakeWm("""
            case "$1" in
              tools)
                echo '{"v":1,"t":"start","tool":"tmux","action":"update","display":"brew upgrade tmux"}'
                echo '{"v":1,"t":"line","text":"Upgrading tmux"}'
                cat "$DIR/done.json"
                ;;
              *) echo '{}' ;;
            esac
            """)
        try fake.answer(
            #"{"v":1,"t":"done","ok":false,"exit":7,"seconds":1.5,"#
                + #""error":{"code":"install_failed","message":"brew failed"},"tool":null}"#,
            as: "done.json"
        )
        let (runner, _) = runner(fake)

        let result = await runner.run(.toolsRun(tool: "tmux", action: "update"), title: "Update tmux")

        #expect(runner.lines == ["$ brew upgrade tmux", "Upgrading tmux"])
        #expect(result.line == "Failed (exit 7): brew failed")
    }

    @Test func anUpdateShowsTheStepLog() async throws {
        let fake = try FakeWm("""
            case "$1" in
              ctl) cat "$DIR/answer.json" ;;
              *) echo '{}' ;;
            esac
            """)
        try fake.answer(#"{"v":1,"ok":true,"action":"update","detail":"installed v0.6.0\nrestarted"}"#)
        let (runner, _) = runner(fake)

        let result = await runner.run(.ctl(.update(tag: "v0.6.0")), title: "Update the agent")

        #expect(result == RunResult(ok: true, exit: 0, message: nil))
        #expect(runner.lines == ["installed v0.6.0", "restarted"])
    }

    @Test func anUpdateDoneWithANoAnswerNoteSaysSoInTheResult() async throws {
        let fake = try FakeWm("""
            case "$1" in
              ctl) cat "$DIR/answer.json" ;;
              *) echo '{}' ;;
            esac
            """)
        try fake.answer(#"{"v":1,"ok":true,"action":"update","detail":"uv tool install rc=0:\nthe agent was neither loaded nor restarted: launchctl did not answer in time\nwatchdog kickstart -k: rc=0"}"#)
        let (runner, _) = runner(fake)

        let result = await runner.run(.ctl(.update(tag: "v0.6.0")), title: "Update the agent")

        let note = "the agent was neither loaded nor restarted: launchctl did not answer in time"
        #expect(result == RunResult(ok: true, exit: 0, message: note))
        #expect(result.line == "Finished (exit 0): " + note)
        #expect(result.isUncertain)
        #expect(!RunResult(ok: true, exit: 0, message: nil).isUncertain)
    }

    @Test func aRunIsAnOwnerActionAndAFreshStatusFollowsIt() async throws {
        let fake = try installWm("echo done")
        let (runner, status) = runner(fake)
        #expect(status.lastOwnerAction == nil)

        await runner.run(.install(watchdog: true), title: "Install")

        #expect(status.lastOwnerAction != nil)
        #expect(fake.calls().last == "status|--json|")
    }

    @Test func dismissForgetsTheLastRun() async throws {
        let fake = try installWm("echo done")
        let (runner, _) = runner(fake)
        await runner.run(.install(watchdog: true), title: "Install")
        #expect(runner.result != nil)

        runner.dismiss()

        #expect(runner.result == nil)
        #expect(runner.lines.isEmpty)
        #expect(runner.shown == nil)
    }

    @Test func aCtlOnItsWayLocksTheActions() async throws {
        let fake = try FakeWm("""
            case "$1" in
              ctl) sleep 1; echo '{"v":1,"ok":true,"action":"restart","detail":""}' ;;
              *) echo '{}' ;;
            esac
            """)
        let (runner, status) = runner(fake)
        #expect(!runner.actionsLocked)

        let restart = Task { await status.ctl(.restart) }
        #expect(await eventually { status.ctlRunning == .restart })
        #expect(runner.actionsLocked)
        #expect(!runner.isBusy)

        _ = await restart.value
        #expect(!runner.actionsLocked)
    }

    @Test func aNewerAgentTakesNoInstall() async throws {
        let fake = try FakeWm("""
            case "$1" in
              status) echo '{"v":2,"ok":true}' ;;
              *) echo installed ;;
            esac
            """)
        let (runner, status) = runner(fake)
        await status.refresh()
        #expect(status.availability == .newerContract)

        let refused = await runner.run(.install(watchdog: true), title: "Install")

        #expect(refused.message == "This agent is newer than the app - update the app")
        #expect(runner.result == refused)
        #expect(runner.shown?.title == "Install")
        #expect(installs(fake) == 0)
    }

    @Test func aCtlOnItsWayRefusesARunAndTheCommandNeverReachesWm() async throws {
        let fake = try FakeWm("""
            case "$1" in
              ctl) sleep 1; echo '{"v":1,"ok":true,"action":"restart","detail":""}' ;;
              install) echo installed ;;
              *) echo '{}' ;;
            esac
            """)
        let (runner, status) = runner(fake)
        let restart = Task { await status.ctl(.restart) }
        #expect(await eventually { status.ctlRunning == .restart })

        let refused = await runner.run(.install(watchdog: true), title: "Install the LaunchAgents")

        #expect(refused == RunResult(ok: false, exit: nil, message: "The agent is restarting", refused: true))
        #expect(runner.result == refused)
        #expect(runner.shown?.title == "Install the LaunchAgents")
        #expect(!runner.isBusy)
        _ = await restart.value
        #expect(installs(fake) == 0)
    }

    @Test func aBusyInstallShowsWhoHoldsTheLock() async throws {
        let fake = try installWm(
            "echo 'Another wm action is running: ctl update since 10:42' >&2; exit 4"
        )
        let (runner, _) = runner(fake)

        let result = await runner.run(.install(watchdog: true), title: "Install")

        #expect(result.line == "Failed (exit 4): Another wm action is running: ctl update since 10:42")
    }

    @Test func anUpdateRunsToItsEndAndCannotBeStopped() async throws {
        let fake = try FakeWm("""
            case "$1" in
              ctl) sleep 1; echo '{"v":1,"ok":true,"action":"update","detail":"installed"}' ;;
              *) echo '{}' ;;
            esac
            """)
        let (runner, _) = runner(fake)
        let update = Task { await runner.run(.ctl(.update(tag: "v0.6.0")), title: "Update the agent") }
        #expect(await eventually { runner.isBusy })
        #expect(!runner.canStop)

        runner.stop()

        #expect(await update.value == RunResult(ok: true, exit: 0, message: nil))
    }
}
