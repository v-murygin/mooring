import Foundation
import Testing
@testable import WMKit

struct RunProgressTests {
    private let start = utc("2026-11-22T10:42:00Z")

    private func progress() -> RunProgress {
        RunProgress(title: "Update tmux", command: .toolsRun(tool: "tmux", action: "update"), startedAt: start)
    }

    @Test func keepsTheLast200Lines() {
        var progress = progress()

        for index in 1...250 {
            progress.append("line \(index)")
        }

        #expect(progress.lines.count == 200)
        #expect(progress.lines.first == "line 51")
        #expect(progress.lines.last == "line 250")
    }

    @Test func theLastLineIsTheNewestNonEmptyLine() {
        var progress = progress()
        #expect(progress.lastLine == nil)

        progress.append("Downloading tmux")
        progress.append("Pouring tmux-3.8.bottle.tar.gz")
        progress.append("")
        progress.append("   ")

        #expect(progress.lastLine == "Pouring tmux-3.8.bottle.tar.gz")
    }

    @Test func elapsedFromTheStart() {
        var progress = progress()

        #expect(progress.elapsed(now: start.addingTimeInterval(41)) == .seconds(41))
        #expect(progress.elapsed(now: start.addingTimeInterval(-5)) == .zero)

        progress.finish(RunResult(ok: true, exit: 0, message: nil), at: start.addingTimeInterval(50))

        #expect(progress.elapsed(now: start.addingTimeInterval(300)) == .seconds(50))
    }

    @Test func resultsDoneFailedWithExitCodeStopped() {
        var running = progress()
        #expect(running.isRunning)
        #expect(running.end == nil)
        #expect(running.resultLine == nil)

        var done = running
        done.finish(RunResult(ok: true, exit: 0, message: nil), at: start)
        #expect(!done.isRunning)
        #expect(done.end == .done)
        #expect(done.resultLine == "Finished (exit 0)")

        var failed = running
        failed.finish(RunResult(ok: false, exit: 1, message: "brew failed"), at: start)
        #expect(failed.end == .failed(exit: 1))
        #expect(failed.resultLine == "Failed (exit 1): brew failed")

        var stopped = running
        stopped.finish(RunResult(ok: false, exit: -15, message: "Stopped by you", stopped: true), at: start)
        #expect(stopped.end == .stopped)
        #expect(stopped.resultLine == "Stopped")

        running.finish(RunResult(ok: false, exit: nil, message: "The agent is restarting", refused: true), at: start)
        #expect(running.end == .refused)
        #expect(running.resultLine == "The agent is restarting")
    }

    @Test func theFirstLineIsTheDollarDisplayOfTheStartEvent() {
        var progress = progress()
        progress.started(display: "brew upgrade tmux")
        for index in 1...250 {
            progress.append("line \(index)")
        }
        progress.finish(RunResult(ok: true, exit: 0, message: nil), at: start)

        #expect(progress.display == "brew upgrade tmux")
        #expect(progress.transcript.first == "$ brew upgrade tmux")
        #expect(progress.transcript.dropFirst().first == "line 51")
        #expect(progress.transcript.last == "Finished (exit 0)")
        #expect(progress.transcript.count == 202)
    }

    @Test func aRunningRowNamesTheRunUntilAnOutputLineArrives() {
        var progress = RunProgress(
            title: "Update the agent to v0.6.0", command: .ctl(.update(tag: "v0.6.0")), startedAt: start
        )
        #expect(progress.runningLine == "Update the agent to v0.6.0")

        progress.append("   ")
        #expect(progress.runningLine == "Update the agent to v0.6.0")

        progress.append("installed v0.6.0")
        #expect(progress.runningLine == "installed v0.6.0")
    }

    @Test func aRunWithoutAStartEventHasNoDollarLine() {
        var progress = RunProgress(title: "Repair the install", command: .install(watchdog: true), startedAt: start)
        progress.append("installed")

        #expect(progress.display == nil)
        #expect(progress.transcript == ["installed"])
    }
}
