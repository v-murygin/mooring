import Foundation
import Observation

/// The action the runner is busy with.
public struct RunningAction: Equatable, Sendable {
    public let title: String
    public let command: WmCommand
    public let startedAt: Date
}

/// How a run ended, as the output sheet's result line says it.
public struct RunResult: Equatable, Sendable {
    public let ok: Bool
    /// The exit code of wm or of the command it ran; nil when nothing ran to an end.
    public let exit: Int?
    public let message: String?
    /// Nothing ran: another action held the agent, or the agent cannot take the command.
    public let refused: Bool

    public init(ok: Bool, exit: Int?, message: String?, refused: Bool = false) {
        self.ok = ok
        self.exit = exit
        self.message = message
        self.refused = refused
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
/// their output for the output sheet.
@MainActor
@Observable
public final class ActionRunner {
    public static let keptLines = 200
    /// How wm's step log says launchctl left a step unknown.
    static let noAnswer = "launchctl did not answer in time"
    /// wm's exit code while another wm action holds the control lock.
    public static let busyExit: Int32 = 4

    public private(set) var running: RunningAction?
    /// The action the output and the result belong to, kept with the result.
    public private(set) var shown: RunningAction?
    public private(set) var endedAt: Date?
    /// The last lines of output, oldest first.
    public private(set) var lines: [String] = []
    /// The last run's end, kept until the owner dismisses it.
    public private(set) var result: RunResult?

    @ObservationIgnored private let status: StatusStore
    @ObservationIgnored private let now: () -> Date
    @ObservationIgnored private var client: WmClient?

    public init(status: StatusStore, now: @escaping () -> Date = Date.init) {
        self.status = status
        self.now = now
    }

    public var isBusy: Bool { running != nil }

    /// Every other action on the agent waits: a run is on its way, a `wm ctl`, the cswap access
    /// check or a pairing.
    public var actionsLocked: Bool { lockReason != nil }

    /// What holds the agent now, in words; nil while nothing does.
    public var lockReason: String? {
        if let running { return BusyReason.of(running.command) }
        if let ctl = status.ctlRunning { return BusyReason.of(ctl) }
        if status.accessChecking { return BusyReason.cswapCheck }
        if status.pairRunning { return BusyReason.pairing }
        return nil
    }

    /// Runs `command` to its end, then a fresh `wm status`. While another run or a `wm ctl` is on
    /// its way the run is refused: the refusal becomes the shown result, unless this runner's own
    /// run is on screen, which it leaves alone.
    @discardableResult
    public func run(_ command: WmCommand, title: String) async -> RunResult {
        if let reason = lockReason {
            return isBusy
                ? RunResult(ok: false, exit: nil, message: reason, refused: true)
                : refuse(command, title: title, reason)
        }
        if let refusal = VersionCheck.refusal(command, availability: status.availability) {
            return refuse(command, title: title, refusal)
        }
        guard let client = status.wmClient() else {
            return refuse(command, title: title, WmOutcome.notFound.problem)
        }
        lines = []
        result = nil
        endedAt = nil
        shown = RunningAction(title: title, command: command, startedAt: now())
        self.client = client
        running = shown
        status.noteOwnerAction()
        let outcome = command.streams
            ? await stream(command, client)
            : await once(command, client)
        running = nil
        self.client = nil
        endedAt = now()
        result = outcome
        await status.refreshAfterAction()
        return outcome
    }

    /// Only a streamed command can be stopped; one JSON answer, such as `wm ctl update`, runs to
    /// its end so the agent is never left half installed.
    public var canStop: Bool { running?.command.streams == true }

    /// Stops the run on its way: SIGTERM through the client, SIGKILL after the grace time.
    public func stop() {
        guard canStop, let running, let client else { return }
        let key = running.command.joinKey
        Task { await client.cancel(joinKey: key) }
    }

    private func refuse(_ command: WmCommand, title: String, _ message: String?) -> RunResult {
        let refusal = RunResult(ok: false, exit: nil, message: message, refused: true)
        lines = []
        shown = RunningAction(title: title, command: command, startedAt: now())
        endedAt = shown?.startedAt
        result = refusal
        return refusal
    }

    /// Forgets the last run once the owner has read it.
    public func dismiss() {
        guard !isBusy else { return }
        result = nil
        lines = []
        shown = nil
        endedAt = nil
    }

    private func stream(_ command: WmCommand, _ client: WmClient) async -> RunResult {
        var done: ToolRunDone?
        var end: WmOutcome = .cancelled
        for await item in client.stream(command) {
            switch item {
            case .event(.start(_, _, let display, _)): append("$ " + display)
            case .event(.line(let text)): append(text)
            case .event(.done(let event)): done = event
            case .text(let text): append(text)
            case .end(let outcome): end = outcome
            }
        }
        if let done {
            return RunResult(ok: done.ok, exit: done.exit, message: done.error?.message)
        }
        guard case .answer(_, let exit) = end else {
            return RunResult(ok: false, exit: nil, message: end.problem)
        }
        // wm prints who holds the control lock as its last line when it answers busy.
        let busy = exit == Self.busyExit ? lines.last : nil
        return RunResult(ok: exit == 0, exit: Int(exit), message: busy)
    }

    private func once(_ command: WmCommand, _ client: WmClient) async -> RunResult {
        let outcome = await client.run(command)
        let exit: Int? = if case .answer(_, let code) = outcome { Int(code) } else { nil }
        switch outcome.reply(StepLog.self) {
        case .ok(let answer):
            let steps = answer.detail.map { $0.split(separator: "\n", omittingEmptySubsequences: false) } ?? []
            if answer.detail?.isEmpty == false {
                steps.forEach { append(String($0)) }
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

    private func append(_ line: String) {
        lines.append(line)
        if lines.count > Self.keptLines {
            lines.removeFirst(lines.count - Self.keptLines)
        }
    }
}
