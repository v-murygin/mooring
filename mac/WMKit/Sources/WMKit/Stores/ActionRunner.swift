import Foundation
import Observation

/// How a run ended, as its result line says it.
public struct RunResult: Equatable, Sendable {
    public let ok: Bool
    /// The exit code of wm or of the command it ran; nil when nothing ran to an end.
    public let exit: Int?
    public let message: String?
    /// Nothing ran: another action held the agent, or the agent cannot take the command.
    public let refused: Bool
    /// It ended because the owner pressed Stop.
    public let stopped: Bool

    public init(ok: Bool, exit: Int?, message: String?, refused: Bool = false, stopped: Bool = false) {
        self.ok = ok
        self.exit = exit
        self.message = message
        self.refused = refused
        self.stopped = stopped
    }

    /// It went through, but a step's outcome is unknown: launchctl did not answer in time.
    public var isUncertain: Bool { ok && message != nil }

    public var line: String {
        guard let exit else { return message ?? (ok ? "Finished" : "Failed") }
        let head = ok ? "Finished (exit \(exit))" : "Failed (exit \(exit))"
        guard let message, !message.isEmpty else { return head }
        return "\(head): \(message)"
    }
}

/// Runs the owner's actions on wm one at a time - installs, updates, tool runs - and keeps
/// each row's last run, its output and its end, until that row runs again.
@MainActor
@Observable
public final class ActionRunner {
    /// How wm's step log says launchctl left a step unknown.
    static let noAnswer = "launchctl did not answer in time"
    /// wm's exit code while another wm action holds the control lock.
    public static let busyExit: Int32 = 4
    /// The error code of wm's done line for a run the owner stopped.
    static let stoppedCode = "cancelled"

    /// The row whose run is on its way.
    public private(set) var running: RunKey?
    /// The command of that run, kept apart from its progress, which changes with every line.
    private var runningCommand: WmCommand?
    private var runs: [RunKey: RunProgress] = [:]
    /// The rows in the order their last run started, oldest first.
    private var order: [RunKey] = []

    @ObservationIgnored private let status: StatusStore
    @ObservationIgnored private let now: () -> Date
    @ObservationIgnored private let afterRun: @MainActor (WmCommand, RunResult) async -> Void
    @ObservationIgnored private var client: WmClient?

    /// `afterRun` gets every run that reached wm, once the fresh status after it is read.
    public init(
        status: StatusStore,
        now: @escaping () -> Date = Date.init,
        afterRun: @escaping @MainActor (WmCommand, RunResult) async -> Void = { _, _ in }
    ) {
        self.status = status
        self.now = now
        self.afterRun = afterRun
    }

    public var isBusy: Bool { running != nil }

    /// The last run started from `key`'s row, on its way or ended.
    public func progress(for key: RunKey) -> RunProgress? {
        runs[key]
    }

    /// The row of the tool's newest run, whichever of its actions it was.
    public func latestKey(tool id: String) -> RunKey? {
        order.last { if case .tool(id, _) = $0 { true } else { false } }
    }

    /// Every other action on the agent waits: a run is on its way, a `wm ctl`, the cswap access
    /// check or a pairing.
    public var actionsLocked: Bool { lockReason != nil }

    /// What holds the agent now, in words; nil while nothing does.
    public var lockReason: String? {
        if let runningCommand { return BusyReason.of(runningCommand) }
        if let ctl = status.ctlRunning { return BusyReason.of(ctl) }
        if status.accessChecking { return BusyReason.cswapCheck }
        if status.pairRunning { return BusyReason.pairing }
        if status.accountSwitching { return BusyReason.accountSwitch }
        return nil
    }

    /// Runs `command` to its end in `key`'s row, then a fresh `wm status`. While another run or a
    /// `wm ctl` is on its way the run is refused, and the refusal shows in `key`'s row, unless
    /// that row's own run is the one on its way, which it leaves alone.
    @discardableResult
    /// `builtIn` runs the command with the agent this app carries, not the one on PATH: the
    /// switch to it from another install.
    public func run(_ command: WmCommand, key: RunKey, title: String, builtIn: Bool = false) async -> RunResult {
        if let reason = lockReason {
            return running == key
                ? RunResult(ok: false, exit: nil, message: reason, refused: true)
                : refuse(command, key: key, title: title, reason)
        }
        if let refusal = VersionCheck.refusal(command, availability: status.availability)
            ?? status.refusal(for: command) {
            return refuse(command, key: key, title: title, refusal)
        }
        guard let client = builtIn ? status.builtIn?() : status.wmClient() else {
            return refuse(command, key: key, title: title, WmOutcome.notFound.problem)
        }
        begin(RunProgress(title: title, command: command, startedAt: now()), key: key)
        self.client = client
        running = key
        runningCommand = command
        status.noteOwnerAction()
        let outcome = command.streams
            ? await stream(command, key: key, client)
            : await once(command, key: key, client)
        running = nil
        runningCommand = nil
        self.client = nil
        runs[key]?.finish(outcome, at: now())
        await status.refreshAfterAction()
        await afterRun(command, outcome)
        return outcome
    }

    /// Only a streamed command can be stopped; one JSON answer, such as `wm ctl update`, runs to
    /// its end so the agent is never left half installed.
    public var canStop: Bool { runningCommand?.streams == true }

    /// Stops the run on its way: SIGTERM through the client, SIGKILL after the grace time.
    public func stop() {
        guard canStop, let runningCommand, let client else { return }
        let joinKey = runningCommand.joinKey
        Task { await client.cancel(joinKey: joinKey) }
    }

    private func begin(_ progress: RunProgress, key: RunKey) {
        runs[key] = progress
        order.removeAll { $0 == key }
        order.append(key)
    }

    private func refuse(_ command: WmCommand, key: RunKey, title: String, _ message: String?) -> RunResult {
        let refusal = RunResult(ok: false, exit: nil, message: message, refused: true)
        var progress = RunProgress(title: title, command: command, startedAt: now())
        progress.finish(refusal, at: progress.startedAt)
        begin(progress, key: key)
        return refusal
    }

    private func stream(_ command: WmCommand, key: RunKey, _ client: WmClient) async -> RunResult {
        var done: ToolRunDone?
        var end: WmOutcome = .cancelled
        for await item in client.stream(command) {
            switch item {
            case .event(.start(_, _, let display, _)): runs[key]?.started(display: display)
            case .event(.line(let text)): runs[key]?.append(text)
            case .event(.done(let event)): done = event
            case .text(let text): runs[key]?.append(text)
            // A join runs in its own sheet, never as a row's run.
            case .join: break
            case .end(let outcome): end = outcome
            }
        }
        if let done {
            return RunResult(
                ok: done.ok, exit: done.exit, message: done.error?.message,
                stopped: done.error?.code == Self.stoppedCode
            )
        }
        guard case .answer(_, let exit) = end else {
            return RunResult(ok: false, exit: nil, message: end.problem, stopped: end == .cancelled)
        }
        // wm prints who holds the control lock as its last line when it answers busy.
        let busy = exit == Self.busyExit ? runs[key]?.lines.last : nil
        return RunResult(ok: exit == 0, exit: Int(exit), message: busy)
    }

    private func once(_ command: WmCommand, key: RunKey, _ client: WmClient) async -> RunResult {
        let outcome = await client.run(command)
        let exit: Int? = if case .answer(_, let code) = outcome { Int(code) } else { nil }
        switch outcome.reply(StepLog.self) {
        case .ok(let answer):
            let steps = answer.detail.map { $0.split(separator: "\n", omittingEmptySubsequences: false) } ?? []
            if answer.detail?.isEmpty == false {
                steps.forEach { runs[key]?.append(String($0)) }
            }
            let unknown = steps.first { $0.contains(Self.noAnswer) }.map(String.init)
            return RunResult(ok: true, exit: exit, message: unknown)
        case let reply:
            return RunResult(ok: false, exit: exit, message: reply.message)
        }
    }

    /// The step log an answer carries, as `wm ctl` writes it.
    private struct StepLog: Decodable, Sendable {
        let detail: String?
    }
}
