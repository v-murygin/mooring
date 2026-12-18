import Foundation

/// The notices for sessions handed over to this Mac: one per handoff record, taken back when
/// the record goes. Not health notices, so the limiter does not hold them.
public enum HandoffNotices {
    public static func id(_ sessionID: Int) -> String {
        "handoff-\(sessionID)"
    }

    public static func notice(for sessionID: Int) -> HealthNotice {
        HealthNotice(
            id: id(sessionID),
            title: "Session \(sessionID) continues on this Mac",
            body: "Click to open it in Terminal.",
            opens: .agent,
            continuesSession: sessionID
        )
    }

    /// Only an agent whose `commands` lists `continue` has `mooring continue`.
    public static func supports(commands: [String]) -> Bool {
        commands.contains("continue")
    }

    /// What changed since `previous`, the sessions noticed so far: a notice for each new record,
    /// and the id of each notice whose record is gone. Nothing is posted when `continue` is
    /// not supported, and what was posted is taken back.
    public static func diff(
        previous: Set<Int>, current: [HandoffRow], supported: Bool
    ) -> (post: [HealthNotice], withdraw: [String]) {
        let now = supported ? Set(current.map(\.sessionId)) : []
        let post = now.subtracting(previous).sorted().map(notice(for:))
        let withdraw = previous.subtracting(now).sorted().map(id)
        return (post, withdraw)
    }
}

/// Where the noticed sessions are kept, so a record still on disk is not announced again
/// at the next launch.
public protocol HandoffNoticedStoring: Sendable {
    func load() -> Set<Int>
    func save(_ sessions: Set<Int>)
}

public struct UserDefaultsHandoffNoticedStore: HandoffNoticedStoring, @unchecked Sendable {
    static let key = "handoffNoticed"
    private let defaults: UserDefaults

    public init(defaults: UserDefaults) {
        self.defaults = defaults
    }

    public func load() -> Set<Int> {
        Set(defaults.array(forKey: Self.key) as? [Int] ?? [])
    }

    public func save(_ sessions: Set<Int>) {
        defaults.set(sessions.sorted(), forKey: Self.key)
    }
}

/// Posts a notice for each handoff record the status shows and withdraws it when the record goes.
@MainActor
public final class HandoffNotifier {
    private let status: StatusStore
    private let poster: any NotificationPosting
    private let store: any HandoffNoticedStoring
    private var noticed: Set<Int>
    private var started = false

    public init(status: StatusStore, poster: any NotificationPosting, store: any HandoffNoticedStoring) {
        self.status = status
        self.poster = poster
        self.store = store
        noticed = store.load()
    }

    public func start() {
        guard !started else { return }
        started = true
        observe()
    }

    public func evaluate() async {
        // Without an agent reading, or before the first `wm status` says what the agent supports,
        // nothing is known about the records: keep what was noticed.
        guard let agent = status.agent ?? status.wm?.agent, let wm = status.wm else { return }
        let rows = agent.handoffs
        let supported = HandoffNotices.supports(commands: wm.commands)
        let result = HandoffNotices.diff(previous: noticed, current: rows, supported: supported)
        noticed = supported ? Set(rows.map(\.sessionId)) : []
        store.save(noticed)
        if !result.withdraw.isEmpty {
            await poster.withdraw(result.withdraw)
        }
        for notice in result.post {
            await poster.post(notice)
        }
    }

    /// Evaluates once now and again on every change of what the notices read.
    private func observe() {
        guard started else { return }
        withObservationTracking {
            _ = status.agent
            _ = status.wm
        } onChange: { [weak self] in
            Task { @MainActor in self?.observe() }
        }
        Task { await evaluate() }
    }
}
