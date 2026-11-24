import Foundation
import Testing
@testable import WMKit

@MainActor
@Suite(.timeLimit(.minutes(1)))
struct ActionRunnerTests {
    private let home = URL(fileURLWithPath: "/Users/owner", isDirectory: true)
    private let state = TempFolder()

    /// A runner over a fake wm. A short time-out keeps a broken stop from hanging the run.
    private func runner(
        _ fake: FakeWm, afterRun: @escaping @MainActor (WmCommand, RunResult) async -> Void = { _, _ in }
    ) -> (ActionRunner, StatusStore) {
        let client = WmClient(
            wm: fake.url, home: home, user: "owner", sshAuthSock: nil, timeout: { _ in .seconds(8) }
        )
        let status = StatusStore(stateDir: state.url, client: client, isAlive: { _ in true })
        return (ActionRunner(status: status, afterRun: afterRun), status)
    }

    private let repair = RunKey.agent(.repair)
    private let watchdog = RunKey.agent(.installWatchdog)
    private let tmuxUpdate = RunKey.tool(id: "tmux", action: "update")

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

    @Test func oneRunAtATimeAcrossKeys() async throws {
        let fake = try installWm("sleep 1; echo installed")
        let (runner, _) = runner(fake)
        #expect(!runner.isBusy)

        let first = Task { await runner.run(.install(watchdog: true), key: repair, title: "Repair the install") }
        #expect(await eventually { runner.isBusy })
        #expect(runner.running == repair)
        #expect(runner.progress(for: repair)?.isRunning == true)
        #expect(runner.progress(for: repair)?.title == "Repair the install")

        let refused = await runner.run(.toolsRun(tool: "tmux", action: "update"), key: tmuxUpdate, title: "Update tmux")
        #expect(refused == RunResult(ok: false, exit: nil, message: "An install of the agent is running", refused: true))
        #expect(refused.line == "An install of the agent is running")
        #expect(runner.progress(for: tmuxUpdate)?.end == .refused)
        #expect(runner.running == repair)

        let result = await first.value
        #expect(result.ok)
        #expect(!runner.isBusy)
        #expect(runner.running == nil)
        #expect(runner.progress(for: repair)?.lines == ["installed"])
        #expect(runner.progress(for: repair)?.end == .done)
        #expect(fake.calls().filter { $0.hasPrefix("tools|") }.isEmpty)

        let second = await runner.run(.install(watchdog: true), key: watchdog, title: "Install the watchdog")
        #expect(second.ok)
        #expect(installs(fake) == 2)
    }

    @Test func aSecondCallForTheRunningKeyLeavesItsProgressAlone() async throws {
        let fake = try installWm("echo first; sleep 1")
        let (runner, _) = runner(fake)
        let first = Task { await runner.run(.install(watchdog: true), key: repair, title: "Repair the install") }
        #expect(await eventually { runner.progress(for: repair)?.lines == ["first"] })

        let refused = await runner.run(.install(watchdog: true), key: repair, title: "Repair the install")

        #expect(refused.refused)
        #expect(runner.progress(for: repair)?.isRunning == true)
        #expect(runner.progress(for: repair)?.lines == ["first"])
        _ = await first.value
        #expect(installs(fake) == 1)
    }

    @Test func progressIsKeptPerKeyUntilThatKeyRunsAgain() async throws {
        let fake = try installWm(#"echo "run $(wc -l < "$DIR/calls.log" | tr -d ' ')""#)
        let (runner, _) = runner(fake)
        #expect(runner.progress(for: repair) == nil)

        await runner.run(.install(watchdog: true), key: repair, title: "Repair the install")
        let repaired = try #require(runner.progress(for: repair))
        await runner.run(.install(watchdog: true), key: watchdog, title: "Install the watchdog")

        #expect(runner.progress(for: repair) == repaired)
        #expect(runner.progress(for: watchdog)?.lines != repaired.lines)

        await runner.run(.install(watchdog: true), key: repair, title: "Repair the install")

        let again = try #require(runner.progress(for: repair))
        #expect(again.lines.count == 1)
        #expect(again.lines != repaired.lines)
        #expect(runner.progress(for: .connection) == nil)
    }

    @Test func theLatestKeyOfAToolIsItsLastRun() async throws {
        let fake = try FakeWm("""
            case "$1" in
              tools) echo '{"v":1,"t":"done","ok":true,"exit":0,"seconds":0.1,"error":null,"tool":null}' ;;
              *) echo '{}' ;;
            esac
            """)
        let (runner, _) = runner(fake)
        let install = RunKey.tool(id: "tmux", action: "install")
        #expect(runner.latestKey(tool: "tmux") == nil)

        await runner.run(.toolsRun(tool: "tmux", action: "install"), key: install, title: "Install tmux")
        await runner.run(.toolsRun(tool: "uv", action: "update"), key: .tool(id: "uv", action: "update"), title: "Update uv")
        #expect(runner.latestKey(tool: "tmux") == install)

        await runner.run(.toolsRun(tool: "tmux", action: "update"), key: tmuxUpdate, title: "Update tmux")
        #expect(runner.latestKey(tool: "tmux") == tmuxUpdate)
        #expect(runner.latestKey(tool: "uv") == .tool(id: "uv", action: "update"))
        #expect(runner.latestKey(tool: "git") == nil)
    }

    @Test func linesKeepTheLast200() async throws {
        let fake = try installWm("i=1; while [ $i -le 250 ]; do echo \"line $i\"; i=$((i+1)); done")
        let (runner, _) = runner(fake)

        await runner.run(.install(watchdog: true), key: repair, title: "Repair the install")

        let lines = try #require(runner.progress(for: repair)?.lines)
        #expect(lines.count == 200)
        #expect(lines.first == "line 51")
        #expect(lines.last == "line 250")
    }

    @Test func stopSendsSigtermThroughTheClient() async throws {
        let fake = try installWm("trap 'echo got TERM >> \"$DIR/signals.log\"; exit 143' TERM; echo started; sleep 30 & wait")
        let (runner, _) = runner(fake)
        let run = Task { await runner.run(.install(watchdog: true), key: repair, title: "Repair the install") }
        #expect(await eventually { runner.progress(for: repair)?.lines == ["started"] })
        #expect(runner.canStop)

        runner.stop()
        let result = await run.value

        #expect(result == RunResult(ok: false, exit: nil, message: "Stopped by you", stopped: true))
        #expect(fake.text("signals.log") == "got TERM\n")
        #expect(runner.progress(for: repair)?.result == result)
        #expect(runner.progress(for: repair)?.end == .stopped)
        #expect(!runner.isBusy)
    }

    @Test func aToolRunStoppedByItsDoneLineReadsStopped() async throws {
        let fake = try FakeWm("""
            case "$1" in
              tools)
                echo '{"v":1,"t":"start","tool":"tmux","action":"update","display":"brew upgrade tmux"}'
                echo '{"v":1,"t":"done","ok":false,"exit":-15,"seconds":1.5,"error":{"code":"cancelled","message":"Stopped by you"},"tool":null}'
                ;;
              *) echo '{}' ;;
            esac
            """)
        let (runner, _) = runner(fake)

        let result = await runner.run(.toolsRun(tool: "tmux", action: "update"), key: tmuxUpdate, title: "Update tmux")

        #expect(result.stopped)
        #expect(runner.progress(for: tmuxUpdate)?.end == .stopped)
    }

    @Test func theResultLineCarriesTheExitCode() async throws {
        let fake = try installWm("echo 'Run wm pair first'; exit 3")
        let (runner, _) = runner(fake)

        let failed = await runner.run(.install(watchdog: true), key: repair, title: "Repair the install")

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

        let result = await runner.run(.toolsRun(tool: "tmux", action: "update"), key: tmuxUpdate, title: "Update tmux")

        let progress = try #require(runner.progress(for: tmuxUpdate))
        #expect(progress.display == "brew upgrade tmux")
        #expect(progress.lines == ["Upgrading tmux"])
        #expect(progress.transcript == ["$ brew upgrade tmux", "Upgrading tmux", "Failed (exit 7): brew failed"])
        #expect(progress.end == .failed(exit: 7))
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

        let result = await runner.run(.ctl(.update(tag: "v0.6.0")), key: .agent(.updateAgent), title: "Update the agent")

        #expect(result == RunResult(ok: true, exit: 0, message: nil))
        #expect(runner.progress(for: .agent(.updateAgent))?.lines == ["installed v0.6.0", "restarted"])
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

        let result = await runner.run(.ctl(.update(tag: "v0.6.0")), key: .agent(.updateAgent), title: "Update the agent")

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

        await runner.run(.install(watchdog: true), key: repair, title: "Repair the install")

        #expect(status.lastOwnerAction != nil)
        #expect(fake.calls().last == "status|--json|")
    }

    /// What the runner handed on after each run, and whether it was still busy then.
    @MainActor
    private final class Handed {
        var runs: [(command: WmCommand, result: RunResult, busy: Bool)] = []
        weak var runner: ActionRunner?
    }

    @Test func afterTheFreshStatusTheRunIsHandedOn() async throws {
        let fake = try installWm("echo done")
        let handed = Handed()
        let (runner, _) = runner(fake) { command, result in
            handed.runs.append((command, result, handed.runner?.isBusy ?? true))
        }
        handed.runner = runner

        let result = await runner.run(.install(watchdog: true), key: repair, title: "Repair the install")
        _ = await runner.run(.install(watchdog: true), key: repair, title: "Repair the install")

        #expect(handed.runs.count == 2)
        #expect(handed.runs.first?.command == .install(watchdog: true))
        #expect(handed.runs.first?.result == result)
        #expect(handed.runs.first?.busy == false)
        #expect(fake.calls().filter { $0.hasPrefix("status|") }.count == 2)
    }

    @Test func aRefusedRunIsNotHandedOn() async throws {
        let fake = try FakeWm("""
            case "$1" in
              ctl) sleep 1; echo '{"v":1,"ok":true,"action":"restart","detail":""}' ;;
              install) echo installed ;;
              *) echo '{}' ;;
            esac
            """)
        let handed = Handed()
        let (runner, status) = runner(fake) { command, result in
            handed.runs.append((command, result, false))
        }
        let restart = Task { await status.ctl(.restart) }
        #expect(await eventually { status.ctlRunning == .restart })

        let refused = await runner.run(.install(watchdog: true), key: repair, title: "Repair the install")

        #expect(refused.refused)
        #expect(handed.runs.isEmpty)
        _ = await restart.value
    }

    @Test func aStoppedRunIsHandedOnAsStopped() async throws {
        let fake = try installWm("echo started; sleep 30 & wait")
        let handed = Handed()
        let (runner, _) = runner(fake) { command, result in
            handed.runs.append((command, result, false))
        }
        let run = Task { await runner.run(.install(watchdog: true), key: repair, title: "Repair the install") }
        #expect(await eventually { runner.progress(for: repair)?.lines == ["started"] })

        runner.stop()
        _ = await run.value

        #expect(handed.runs.count == 1)
        #expect(handed.runs.first?.command == .install(watchdog: true))
        #expect(handed.runs.first?.result.stopped == true)
    }

    @Test func anOutputLineLeavesTheLockUntouched() async throws {
        // Each line waits for the test's gate file, so no timing decides which line is shown.
        let fake = try installWm("""
            echo first
            while [ ! -f "$DIR/gate-1" ]; do sleep 0.02; done
            echo second
            while [ ! -f "$DIR/gate-2" ]; do sleep 0.02; done
            echo third
            """)
        let (runner, _) = runner(fake)
        let run = Task { await runner.run(.install(watchdog: true), key: repair, title: "Repair the install") }
        #expect(await eventually { runner.progress(for: repair)?.lines == ["first"] })
        let changed = Changed()

        withObservationTracking {
            _ = runner.lockReason
            _ = runner.actionsLocked
            _ = runner.canStop
            _ = runner.isBusy
        } onChange: {
            changed.set()
        }
        FileManager.default.createFile(atPath: fake.folder.file("gate-1").path, contents: nil)
        #expect(await eventually { runner.progress(for: repair)?.lines.count == 2 })

        #expect(!changed.value)
        FileManager.default.createFile(atPath: fake.folder.file("gate-2").path, contents: nil)
        _ = await run.value
        #expect(changed.value)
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

        let refused = await runner.run(.install(watchdog: true), key: repair, title: "Repair the install")

        #expect(refused.message == "This agent is newer than the app - update the app")
        #expect(runner.progress(for: repair)?.result == refused)
        #expect(runner.progress(for: repair)?.title == "Repair the install")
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

        let refused = await runner.run(.install(watchdog: true), key: .connection, title: "Install the LaunchAgents")

        #expect(refused == RunResult(ok: false, exit: nil, message: "The agent is restarting", refused: true))
        #expect(runner.progress(for: .connection)?.result == refused)
        #expect(runner.progress(for: .connection)?.end == .refused)
        #expect(!runner.isBusy)
        _ = await restart.value
        #expect(installs(fake) == 0)
    }

    @Test func aBusyInstallShowsWhoHoldsTheLock() async throws {
        let fake = try installWm(
            "echo 'Another wm action is running: ctl update since 10:42' >&2; exit 4"
        )
        let (runner, _) = runner(fake)

        let result = await runner.run(.install(watchdog: true), key: repair, title: "Repair the install")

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
        let update = Task {
            await runner.run(.ctl(.update(tag: "v0.6.0")), key: .agent(.updateAgent), title: "Update the agent")
        }
        #expect(await eventually { runner.isBusy })
        #expect(!runner.canStop)

        runner.stop()

        #expect(await update.value == RunResult(ok: true, exit: 0, message: nil))
    }
}
