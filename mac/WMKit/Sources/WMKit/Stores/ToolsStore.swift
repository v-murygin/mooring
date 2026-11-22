import Foundation
import Observation

/// A tool command waiting for the owner's confirmation.
public struct ToolRunRequest: Equatable, Sendable {
    public let confirm: CommandConfirm
    public let command: WmCommand
    /// The title of the output sheet.
    public let title: String
}

/// What pressing a tool's button does.
public enum ToolStep: Equatable, Sendable {
    /// Ask first, then run the command.
    case confirm(ToolRunRequest)
    /// Put the line on the pasteboard; nothing runs.
    case copy(String)
    /// The Keychain access check, from this app's session.
    case check
    /// Nothing happens; the text says why.
    case refused(String)
}

/// The last `wm tools` discovery.
@MainActor
@Observable
public final class ToolsStore {
    public private(set) var loading = false
    private var lastReport: ToolsReport?
    private var lastProblem: String?

    /// The last scan, while the agent still takes `wm tools`: one that turned older or newer than
    /// the app keeps no rows or buttons from before.
    public var report: ToolsReport? { refusal == nil ? lastReport : nil }

    /// Why there is no report: the agent's version, or how the last scan failed.
    public var problem: String? { refusal ?? lastProblem }

    /// Why this agent cannot take `wm tools` or the access check; nil when it can.
    public var refusal: String? { VersionCheck.refusal(.tools, availability: status.availability) }
    public var checking: Bool { status.accessChecking }
    public private(set) var cswapCheck: CswapCheck?

    @ObservationIgnored private let status: StatusStore
    @ObservationIgnored private var rescan: Task<Void, Never>?

    public init(status: StatusStore) {
        self.status = status
    }

    public func load() async {
        guard refusal == nil else {
            lastReport = nil
            return
        }
        guard let client = status.wmClient() else {
            lastProblem = WmOutcome.notFound.problem
            return
        }
        loading = true
        let reply = await client.run(.tools).reply(ToolsReport.self)
        loading = false
        if case .ok(let report) = reply {
            lastReport = report
            lastProblem = nil
        } else {
            lastProblem = reply.message
        }
    }

    /// Every button waits while a run, a `wm ctl`, the access check or another wm action holds
    /// the control lock.
    public func locked(by runner: ActionRunner) -> Bool {
        lock(by: runner) != nil
    }

    /// Why every button waits; nil when none does.
    public func lock(by runner: ActionRunner) -> ToolLock? {
        if checking { return .accessCheck }
        if let reason = runner.lockReason { return .action(reason) }
        guard let holder = report?.busy else { return nil }
        return holder.action == "tools run" ? .action(BusyReason.install) : .agentBusy(holder.action)
    }

    public func now() -> Date { status.now() }

    public var holderLine: String? {
        ToolRowDisplay.holderLine(report?.busy, now: status.now())
    }

    /// What pressing `action` of `tool` does.
    public func step(for tool: ToolRow, action: ToolAction, runner: ActionRunner) -> ToolStep {
        let button = ToolRowDisplay.button(action, lock: lock(by: runner))
        guard button.enabled, let kind = action.kind.value else {
            return .refused(button.help ?? BusyReason.install)
        }
        switch kind {
        case .copy:
            return .copy(ToolRowDisplay.copyText(action))
        case .check:
            return .check
        case .run:
            let request = ToolRunRequest(
                confirm: ToolConfirm.make(tool: tool, action: action),
                command: .toolsRun(tool: tool.id, action: action.id),
                title: "\(action.label) \(tool.name)"
            )
            return .confirm(request)
        }
    }

    public func checkCswap() async {
        if let refusal = VersionCheck.refusal(.prepareCswap, availability: status.availability) {
            cswapCheck = .refused(refusal)
            return
        }
        guard !checking, let client = status.wmClient() else { return }
        status.accessChecking = true
        cswapCheck = nil
        let reply = await client.run(.prepareCswap).reply(PreparedCswap.self)
        status.accessChecking = false
        switch reply {
        case .ok(let prepared):
            cswapCheck = .reads(accounts: prepared.accounts, agentReadAt: prepared.agentReadAt)
        case .failed(let failure):
            cswapCheck = .failed(code: failure.code, message: failure.message)
        default:
            cswapCheck = .failed(code: nil, message: reply.message ?? "cswap did not answer")
        }
    }

    /// Scans again every few seconds while the owner is busy outside the app, until told to stop.
    public func rescanWhileWaiting(_ waiting: Bool) {
        guard waiting else {
            rescan?.cancel()
            rescan = nil
            return
        }
        guard rescan == nil else { return }
        rescan = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: RefreshCadence.toolsRescan)
                guard !Task.isCancelled, let self else { return }
                await self.load()
            }
        }
    }
}
