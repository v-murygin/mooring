import Darwin
import Foundation
import Observation
import os

/// What the app can do with this Mac's `wm`.
public enum WmAvailability: Equatable, Sendable {
    case unknown
    case missing
    /// An agent from before the JSON commands (0.4.x).
    case preContract
    case ready
    /// The agent writes a contract version above the one this app reads.
    case newerContract
}

/// `status.json` as a reading of the running agent.
public enum AgentFileState: Equatable, Sendable {
    /// Not read yet.
    case unknown
    case fresh
    /// Older than the stale limit while the pid that wrote it runs.
    case stale(seconds: Int)
    /// No file and launchd runs no agent, or the pid that wrote it is gone.
    case stopped
    /// No file although launchd runs the agent.
    case missing
    case unreadable
    case newerContract

    public static func evaluate(
        _ reading: ContractReading<AgentStatus>?, job: JobState?, now: Date, isAlive: (Int) -> Bool
    ) -> AgentFileState {
        switch reading {
        case nil:
            return job?.running == true ? .missing : .stopped
        case .newer:
            return .newerContract
        case .unreadable:
            return .unreadable
        case .value(let status):
            guard isAlive(status.pid) else { return .stopped }
            let age = max(0, Int(now.timeIntervalSince(status.writtenAt)))
            return age > RefreshCadence.staleAfterSeconds ? .stale(seconds: age) : .fresh
        }
    }
}

/// The agent's two state files and the last `wm status`, kept current by a directory
/// watch, a poll and `wm status` calls at the cadence of `RefreshCadence`. The last reading
/// stays while a new one is on its way.
@MainActor
@Observable
public final class StatusStore {
    public private(set) var agent: AgentStatus?
    public private(set) var watchdog: WatchdogStatus?
    public private(set) var wm: WmStatus?
    public private(set) var availability: WmAvailability = .unknown
    public private(set) var agentFile: AgentFileState = .unknown
    /// Why the last `wm status` gave no answer; nil after one that did.
    public private(set) var wmProblem: String?
    /// The name of the CLI file the app runs, for its commands and versions: `wm` for an agent
    /// older than the `mooring` name, else `mooring`, also while there is none.
    public private(set) var cliName: String
    /// A `wm status` is on its way.
    public private(set) var refreshing = false
    /// The `wm ctl` on its way.
    public private(set) var ctlRunning: CtlAction?
    /// The cswap access check is on its way: it holds the Keychain, so no other action starts.
    public internal(set) var accessChecking = false
    /// A `wm pair` is on its way: the agent's pairing changes under it, so no other action starts.
    public internal(set) var pairRunning = false
    /// A `wm accounts switch` is on its way.
    public internal(set) var accountSwitching = false
    public private(set) var lastOwnerAction: Date?
    /// Since when `status.json` has been missing while launchd runs the agent.
    public private(set) var agentFileMissingSince: Date?

    public var menuOpen = false {
        didSet { if menuOpen != oldValue { visibilityChanged(opened: menuOpen) } }
    }

    public var settingsOpen = false {
        didSet { if settingsOpen != oldValue { visibilityChanged(opened: settingsOpen) } }
    }

    public var visible: Bool { menuOpen || settingsOpen }

    @ObservationIgnored private var client: WmClient? {
        didSet { update(\.cliName, WmLocator.cliName(for: client?.wm)) }
    }
    @ObservationIgnored private let relocate: (() -> WmClient?)?
    /// A client for the agent this app carries, while it has one.
    @ObservationIgnored public let builtIn: (() -> WmClient?)?
    @ObservationIgnored private let stateDir: URL
    /// The clock the readings are aged by; frozen in fixture mode.
    @ObservationIgnored public let now: () -> Date
    @ObservationIgnored private let isAlive: (Int) -> Bool
    @ObservationIgnored private var watcher: DirectoryWatcher?
    @ObservationIgnored private var fileLoop: Task<Void, Never>?
    @ObservationIgnored private var wmLoop: Task<Void, Never>?
    @ObservationIgnored private var started = false
    @ObservationIgnored private var refreshCount = 0
    /// Counts the refreshes started, and the latest one whose answer was applied.
    @ObservationIgnored private var refreshesStarted = 0
    @ObservationIgnored private var refreshApplied = 0
    @ObservationIgnored private var wmAvailability: WmAvailability = .unknown
    @ObservationIgnored private var filesAreNewer = false
    @ObservationIgnored private var hadAgentFile = false
    @ObservationIgnored private var refreshObservers: [@MainActor () -> Void] = []
    @ObservationIgnored private var loadingRefusal: @MainActor () -> String? = { nil }

    /// `relocate` looks for wm again while there is no client, so a wm installed while the
    /// app runs is found.
    public init(
        stateDir: URL,
        client: WmClient?,
        now: @escaping () -> Date = Date.init,
        isAlive: @escaping (Int) -> Bool,
        relocate: (() -> WmClient?)? = nil,
        builtIn: (() -> WmClient?)? = nil
    ) {
        self.stateDir = stateDir
        self.client = client
        self.cliName = WmLocator.cliName(for: client?.wm)
        self.now = now
        self.isAlive = isAlive
        self.relocate = relocate
        self.builtIn = builtIn
    }

    /// True while a process with this pid exists, also one owned by another user.
    public static func processIsAlive(_ pid: Int) -> Bool {
        guard pid > 0, let pid = pid_t(exactly: pid) else { return false }
        return kill(pid, 0) == 0 || errno == EPERM
    }

    public func start() {
        guard !started else { return }
        started = true
        watcher = DirectoryWatcher(url: stateDir) { [weak self] in self?.readFiles() }
        watcher?.start()
        readFiles()
        Task { await refresh() }
        schedule()
    }

    public func stop() {
        started = false
        watcher?.stop()
        watcher = nil
        fileLoop?.cancel()
        wmLoop?.cancel()
        fileLoop = nil
        wmLoop = nil
    }

    public func refresh() async {
        await refresh(fresh: false)
    }

    /// A `wm status` that starts now: one already on its way may describe the state before
    /// the owner's action.
    public func refreshAfterAction() async {
        await refresh(fresh: true)
    }

    /// `reason` says why no command that loads the jobs may run now (nil: it may). Every start,
    /// update and install passes this one gate, through `ctl` and `ActionRunner.run`.
    public func refusesLoading(_ reason: @escaping @MainActor () -> String?) {
        loadingRefusal = reason
    }

    /// Why `command` may not run now; nil for one that does not load the jobs.
    public func refusal(for command: WmCommand) -> String? {
        LoginItemsGate.loads(command) ? loadingRefusal() : nil
    }

    /// Runs `action` after every `wm status`, whether it answered or not.
    public func onRefresh(_ action: @escaping @MainActor () -> Void) {
        refreshObservers.append(action)
    }

    private func refresh(fresh: Bool) async {
        defer { refreshObservers.forEach { $0() } }
        guard let client = wmClient() else {
            apply(.notFound)
            readFiles()
            return
        }
        refreshCount += 1
        refreshing = true
        refreshesStarted += 1
        let started = refreshesStarted
        let outcome = await client.run(.status, fresh: fresh)
        refreshCount -= 1
        refreshing = refreshCount > 0
        // An answer that started before the one already applied is older; it never wins.
        if started > refreshApplied {
            refreshApplied = started
            apply(outcome)
        }
        readFiles()
    }

    /// Start, Stop, Restart or Update, then a fresh `wm status`.
    public func ctl(_ action: CtlAction) async -> WmOutcome {
        guard let client = wmClient() else { return .notFound }
        if let reason = refusal(for: .ctl(action)) { return .refused(reason) }
        noteOwnerAction()
        ctlRunning = action
        let outcome = await client.run(.ctl(action))
        ctlRunning = nil
        await refreshAfterAction()
        return outcome
    }

    /// The owner started something on the agent from the app: Start, an install, an update.
    public func noteOwnerAction() {
        lastOwnerAction = now()
    }

    /// Which agent this Mac runs: the built-in one, another install, or none.
    public func builtInUse(appBundle: URL) -> BuiltInAgent.Use {
        BuiltInAgent.use(located: wmClient()?.wm, appBundle: appBundle, isExecutable: ToolLocator.isExecutableFile)
    }

    /// The `mooring` this app runs, looked for again while there is none.
    public func mooringCLI() -> URL? {
        wmClient()?.wm
    }

    /// The client, looked for again while there is none.
    func wmClient() -> WmClient? {
        if client == nil {
            client = relocate?()
        }
        return client
    }

    func readFiles() {
        let agentReading = read(AgentStatus.self, "status.json")
        let watchdogReading = read(WatchdogStatus.self, "watchdog.json")
        var newer = false
        switch agentReading {
        case .value(let status): update(\.agent, status)
        case .newer: update(\.agent, nil); newer = true
        case .unreadable, nil: update(\.agent, nil)
        }
        switch watchdogReading {
        case .value(let status): update(\.watchdog, status)
        case .newer: update(\.watchdog, nil); newer = true
        case .unreadable, nil: update(\.watchdog, nil)
        }
        filesAreNewer = newer
        let hadAgent = hadAgentFile
        hadAgentFile = agent != nil
        let file = AgentFileState.evaluate(
            agentReading, job: wm?.jobs.agent, now: now(), isAlive: isAlive
        )
        update(\.agentFile, file)
        update(\.agentFileMissingSince, file == .missing ? (agentFileMissingSince ?? now()) : nil)
        // The file goes with the agent: `wm status` says whether it was stopped or restarted.
        if hadAgent, agent == nil, started { Task { await refresh() } }
        publishAvailability()
    }

    private func read<Value: Decodable>(_ type: Value.Type, _ name: String) -> ContractReading<Value>? {
        guard let data = try? Data(contentsOf: stateDir.appending(path: name)) else { return nil }
        return ContractDecoder.read(Value.self, from: data)
    }

    private func apply(_ outcome: WmOutcome) {
        let reply = outcome.reply(WmStatus.self)
        update(\.wmProblem, reply.message)
        switch reply {
        case .ok(let status):
            update(\.wm, status)
            wmAvailability = .ready
        case .newerContract:
            update(\.wm, nil)
            wmAvailability = .newerContract
        case .failed:
            break
        case .problem(.notFound):
            update(\.wm, nil)
            client = nil
            wmAvailability = .missing
        case .problem(.preContract):
            update(\.wm, nil)
            wmAvailability = .preContract
        case .problem:
            break
        }
        publishAvailability()
    }

    private func publishAvailability() {
        let value: WmAvailability =
            filesAreNewer && wmAvailability != .missing ? .newerContract : wmAvailability
        guard value != availability else { return }
        availability = value
        Self.logger.info("wm availability: \(String(describing: value), privacy: .public)")
    }

    private static let logger = Logger(
        subsystem: Bundle.main.bundleIdentifier ?? AppIdentity.bundleID, category: "status"
    )

    private func visibilityChanged(opened: Bool) {
        if opened {
            readFiles()
            Task { await refresh() }
        }
        if started {
            schedule()
        }
    }

    /// The poll of the files and the `wm status` timer, at the cadence for the visibility now.
    private func schedule() {
        fileLoop?.cancel()
        wmLoop?.cancel()
        let visible = visible
        fileLoop = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: RefreshCadence.files(visible: visible))
                guard !Task.isCancelled, let self else { return }
                if self.watcher?.isWatching == false {
                    self.watcher?.start()
                }
                self.readFiles()
            }
        }
        wmLoop = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: RefreshCadence.wmStatus(visible: visible))
                guard !Task.isCancelled, let self else { return }
                await self.refresh()
            }
        }
    }

    /// Assigns only a changed value, so a poll that reads the same file tells no view.
    private func update<Value: Equatable>(
        _ keyPath: ReferenceWritableKeyPath<StatusStore, Value>, _ value: Value
    ) {
        if self[keyPath: keyPath] != value {
            self[keyPath: keyPath] = value
        }
    }
}
