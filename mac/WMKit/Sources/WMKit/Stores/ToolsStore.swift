import Foundation
import Observation

/// A tool command waiting for the owner's confirmation.
public struct ToolRunRequest: Equatable, Sendable {
    public let confirm: CommandConfirm
    public let command: WmCommand
    /// The title of the run.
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
    /// A `wm tools latest` is on its way.
    public private(set) var checkingLatest = false
    /// The last `wm tools latest` gave no answer.
    public private(set) var latestFailed = false
    /// What each tool's version was when its run started, to tell a rescanned row from a stale one.
    public private(set) var versionBeforeRun: [String: String] = [:]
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
    @ObservationIgnored private var terminalFollow: Task<Void, Never>?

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

    /// How long a check of the newest versions stays good when the tab opens.
    static let checkGoodFor: TimeInterval = 6 * 3600

    /// This agent knows `wm tools latest`. An agent not read yet is taken to know it.
    public var checksUpdates: Bool {
        status.wm == nil || Capabilities.from(status.wm).toolUpdates
    }

    /// The tab opened: the tools are scanned, and the newest versions are looked up when the last
    /// look is older than six hours or never happened.
    public func refreshOnOpen() async {
        if status.wm == nil { await status.refresh() }
        await load()
        if checkDue(now: status.now()) { await checkLatest() }
    }

    public func checkDue(now: Date) -> Bool {
        guard status.wm != nil, checksUpdates, report != nil else { return false }
        guard let checkedAt = report?.latestCheckedAt else { return true }
        return now.timeIntervalSince(checkedAt) > Self.checkGoodFor
    }

    /// Looks up the newest versions; the answer is the scan with their verdicts.
    public func checkLatest() async {
        guard checksUpdates, !checkingLatest, let client = status.wmClient() else { return }
        checkingLatest = true
        let reply = await client.run(.toolsLatest).reply(ToolsReport.self)
        checkingLatest = false
        if case .ok(let report) = reply {
            lastReport = report
            lastProblem = nil
            latestFailed = false
        } else {
            latestFailed = true
        }
    }

    /// A confirmed run of `tool` is about to start: its row's version now is the one before it.
    public func runStarting(tool id: String) {
        versionBeforeRun[id] = report?.tools.first { $0.id == id }?.version
    }

    /// The tool's last run for its row: a finished one gives way once a check answered after it ended.
    public func progress(for tool: String, runner: ActionRunner) -> RunProgress? {
        guard let key = runner.latestKey(tool: tool), let run = runner.progress(for: key) else { return nil }
        if let ended = run.endedAt, let checked = report?.latestCheckedAt, checked > ended { return nil }
        return run
    }

    /// A finished tool run: the tool is scanned again, the versions are not fetched again.
    public func rediscover(after command: WmCommand) async {
        if case .toolsRun = command { await load() }
    }

    /// The `.command` file that runs `tool`'s `action` in Terminal through the CLI this app found;
    /// nil when there is no CLI or an id is not a plain word.
    public func terminalFile(in folder: URL, tool: String, action: String) throws -> URL? {
        guard let cli = status.wmClient()?.wm else { return nil }
        return try ToolTerminalFile.write(in: folder, cli: cli, tool: tool, action: action)
    }

    /// Check Now waits for the same things every other button waits for.
    public func checkNowButton(runner: ActionRunner) -> ToolButton {
        let title = ToolRowDisplay.checkNow
        if let lock = lock(by: runner) { return ToolButton(title: title, enabled: false, help: lock.help) }
        guard checksUpdates else {
            return ToolButton(title: title, enabled: false, help: ToolRowDisplay.updatesUnsupported)
        }
        return ToolButton(title: title, enabled: !checkingLatest, help: nil)
    }

    public var updatesFooter: String {
        if latestFailed, checksUpdates { return ToolRowDisplay.checkFailed }
        return ToolRowDisplay.updatesFooter(
            checkedAt: report?.latestCheckedAt, supported: checksUpdates, now: status.now()
        )
    }

    /// The button for `action` of `tool`: disabled while a lock holds the agent, and tmux's update
    /// while a session runs.
    public func button(for tool: ToolRow, action: ToolAction, runner: ActionRunner) -> ToolButton {
        ToolRowDisplay.button(
            action, tool: tool.id, lock: lock(by: runner), sessionsLive: status.agent?.sessionsLive ?? 0
        )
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
        let button = button(for: tool, action: action, runner: runner)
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

    /// After Open in Terminal: scans every `interval` while the Terminal run holds the lock and once
    /// more when it ends, so the row leaves "Update available". Gives up after `wait` when no run
    /// ever took the lock, and `limit` after the lock was first seen.
    public func followTerminalRun(
        every interval: Duration = RefreshCadence.toolsRescan,
        waitingFor wait: Duration = .seconds(120),
        followingFor limit: Duration = .seconds(1800)
    ) async {
        let clock = ContinuousClock()
        let started = clock.now
        var firstBusy: ContinuousClock.Instant?
        while !Task.isCancelled {
            try? await Task.sleep(for: interval)
            guard !Task.isCancelled else { return }
            await load()
            if report?.busy != nil {
                let since = firstBusy ?? clock.now
                firstBusy = since
                if clock.now - since >= limit { return }
            } else if firstBusy != nil || clock.now - started >= wait {
                return
            }
        }
    }

    /// Follows a Terminal run in the background until it ends, or until the tab is left.
    public func startFollowingTerminalRun() {
        terminalFollow?.cancel()
        terminalFollow = Task { [weak self] in await self?.followTerminalRun() }
    }

    public func stopFollowingTerminalRun() {
        terminalFollow?.cancel()
        terminalFollow = nil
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
