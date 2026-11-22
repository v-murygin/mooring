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
    public private(set) var report: ToolsReport?
    public private(set) var loading = false
    /// Why the last scan gave no report.
    public private(set) var problem: String?
    public var checking: Bool { status.accessChecking }
    public private(set) var cswapCheck: CswapCheck?

    @ObservationIgnored private let status: StatusStore
    @ObservationIgnored private var rescan: Task<Void, Never>?

    public init(status: StatusStore) {
        self.status = status
    }

    public func load() async {
        guard let client = status.wmClient() else {
            problem = WmOutcome.notFound.problem
            return
        }
        loading = true
        let reply = await client.run(.tools).reply(ToolsReport.self)
        loading = false
        if case .ok(let report) = reply {
            self.report = report
            problem = nil
        } else {
            problem = reply.message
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
        if runner.actionsLocked { return .install }
        guard let holder = report?.busy else { return nil }
        return holder.action == "tools run" ? .install : .agentBusy(holder.action)
    }

    public func now() -> Date { status.now() }

    public var holderLine: String? {
        ToolRowDisplay.holderLine(report?.busy, now: status.now())
    }

    /// What pressing `action` of `tool` does.
    public func step(for tool: ToolRow, action: ToolAction, runner: ActionRunner) -> ToolStep {
        let button = ToolRowDisplay.button(action, lock: lock(by: runner))
        guard button.enabled, let kind = action.kind.value else {
            return .refused(button.help ?? ActionRunner.busyMessage)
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
