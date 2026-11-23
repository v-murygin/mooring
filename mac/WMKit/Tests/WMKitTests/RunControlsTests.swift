import Foundation
import Testing
@testable import WMKit

@MainActor
@Suite(.timeLimit(.minutes(1)))
struct RunControlsTests {
    private func progress(_ result: RunResult?) -> RunProgress {
        var run = RunProgress(
            title: "Update uv", command: .toolsRun(tool: "uv", action: "update"),
            startedAt: utc("2026-11-22T05:00:00Z")
        )
        if let result { run.finish(result, at: utc("2026-11-22T05:00:05Z")) }
        return run
    }

    @Test func showOutputIsOfferedAfterADoneFailedOrStoppedRun() {
        #expect(progress(RunResult(ok: true, exit: 0, message: nil)).offersOutput)
        #expect(progress(RunResult(ok: false, exit: 1, message: nil)).offersOutput)
        #expect(progress(RunResult(ok: false, exit: nil, message: nil, stopped: true)).offersOutput)
    }

    @Test func showOutputIsNotOfferedWhileRunningOrAfterARefusal() {
        #expect(!progress(nil).offersOutput)
        #expect(!progress(RunResult(ok: false, exit: nil, message: "Another install is running", refused: true)).offersOutput)
    }

    @Test func stopIsOfferedOnlyOnTheRowThatRunsAndOnlyForAStream() async throws {
        let fake = try FakeWm("""
            if [ "$1" = tools ]; then echo '{"t":"line","text":"working"}'; sleep 1; else echo '{}'; fi
            """)
        let client = WmClient(
            wm: fake.url, home: URL(fileURLWithPath: "/Users/owner"), user: "owner", sshAuthSock: nil,
            timeout: { _ in .seconds(8) }
        )
        let state = TempFolder()
        let status = StatusStore(stateDir: state.url, client: client, isAlive: { _ in true })
        let runner = ActionRunner(status: status)
        let key = RunKey.tool(id: "uv", action: "update")
        #expect(!runner.offersStop(for: key))

        let run = Task { await runner.run(.toolsRun(tool: "uv", action: "update"), key: key, title: "Update uv") }
        #expect(await eventually { runner.isBusy })

        #expect(runner.offersStop(for: key))
        #expect(!runner.offersStop(for: .tool(id: "tmux", action: "update")))
        _ = await run.value
        #expect(!runner.offersStop(for: key))
    }
}
