import AppKit
import Foundation
import Observation
import os

/// Tells the owner about agent problems while the app runs: it reads the status store on
/// every change and every 30 s, and the limiter decides what is worth a notice. Quiet for
/// 3 min after launch and after a wake, and for 2 min after the owner acts from the app.
@MainActor
public final class HealthNotifier {
    public static let tickSeconds: TimeInterval = 30
    public static let tick: Duration = .seconds(tickSeconds)

    private let status: StatusStore
    private let poster: any NotificationPosting
    private let clock: () -> Date
    private let onOpen: (SettingsTab) -> Void
    private let isEnabled: () -> Bool
    private var limiter = NoticeLimiter()
    private var seenOwnerAction: Date?
    private var lastEvaluated: Date?
    private var started = false
    private var timer: Task<Void, Never>?
    private var wakeObserver: NSObjectProtocol?

    /// `limiterClock` times the holds and quiet times; the status store's own clock times the
    /// state files.
    public init(
        status: StatusStore,
        poster: any NotificationPosting,
        limiterClock: @escaping () -> Date = Date.init,
        onOpen: @escaping (SettingsTab) -> Void,
        isEnabled: @escaping () -> Bool = { true }
    ) {
        self.status = status
        self.poster = poster
        clock = limiterClock
        self.onOpen = onOpen
        self.isEnabled = isEnabled
        seenOwnerAction = status.lastOwnerAction
        limiter.quiet(until: limiterClock().addingTimeInterval(NoticeLimiter.quietAfterWake))
    }

    public func start() {
        guard !started else { return }
        started = true
        observe()
        timer = Task { [weak self] in
            while !Task.isCancelled {
                let before = self?.clock()
                try? await Task.sleep(for: Self.tick)
                guard !Task.isCancelled, let self else { return }
                // A tick long overdue is a wake whose notification has not come in yet.
                if let before, self.clock().timeIntervalSince(before) > 2 * Self.tickSeconds {
                    self.deviceWoke()
                }
                await self.evaluate()
            }
        }
        wakeObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didWakeNotification, object: nil, queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { self?.deviceWoke() }
        }
    }

    public func stop() {
        started = false
        timer?.cancel()
        timer = nil
        if let wakeObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(wakeObserver)
        }
        wakeObserver = nil
    }

    /// The Mac woke: the agent needs a moment to reconnect.
    public func deviceWoke() {
        limiter.quiet(until: clock().addingTimeInterval(NoticeLimiter.quietAfterWake))
    }

    /// The owner clicked a notice.
    public func open(userInfo: [AnyHashable: Any]) {
        onOpen(NotificationCenterPoster.tab(from: userInfo))
    }

    /// `afterChange` is a pass a status change started: one that comes after a wake, before
    /// the overdue tick or the wake notification, finds a gap of over two ticks and quiets first.
    public func evaluate(afterChange: Bool = false) async {
        let now = clock()
        if afterChange, let lastEvaluated, now.timeIntervalSince(lastEvaluated) > 2 * Self.tickSeconds {
            deviceWoke()
        }
        lastEvaluated = now
        if status.lastOwnerAction != seenOwnerAction {
            seenOwnerAction = status.lastOwnerAction
            if seenOwnerAction != nil {
                limiter.ownerActed(at: now)
            }
        }
        let agent = status.agent ?? status.wm?.agent
        let raw = HealthRules.raw(
            wm: status.wm, agent: agent, watchdog: status.watchdog, now: status.now(),
            fileMissingSince: status.agentFileMissingSince
        )
        let notices = limiter.step(raw: raw, now: now, facts: HealthRules.facts(wm: status.wm, agent: agent))
        guard isEnabled() else { return }
        for notice in notices {
            Self.logger.info("notice \(notice.id, privacy: .public)")
            if notice.id == HealthNotice.recoveredID {
                // "Back" replaces the problems it ends in Notification Center.
                await poster.withdraw(HealthCondition.allCases.filter(\.tellsRecovery).map(\.rawValue))
            }
            await poster.post(notice)
        }
    }

    /// Evaluates once now and again on every change of what the rules read.
    private func observe() {
        guard started else { return }
        withObservationTracking {
            _ = status.agent
            _ = status.watchdog
            _ = status.wm
            _ = status.lastOwnerAction
        } onChange: { [weak self] in
            Task { @MainActor in self?.observe() }
        }
        Task { await evaluate(afterChange: true) }
    }

    private static let logger = Logger(
        subsystem: Bundle.main.bundleIdentifier ?? AppIdentity.bundleID, category: "notices"
    )
}
