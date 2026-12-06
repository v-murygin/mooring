import Foundation

/// One notification: its id is also its thread, so each kind of problem has one thread.
public struct HealthNotice: Equatable, Sendable {
    public let id: String
    public let title: String
    public let body: String
    /// The Settings tab a click opens.
    public let opens: SettingsTab
    /// The handed-over session a click continues in Terminal; nil for a notice that opens a tab.
    public let continuesSession: Int?

    public init(id: String, title: String, body: String, opens: SettingsTab, continuesSession: Int? = nil) {
        self.id = id
        self.title = title
        self.body = body
        self.opens = opens
        self.continuesSession = continuesSession
    }

    public static func problem(_ condition: HealthCondition, facts: HealthFacts, now: Date) -> HealthNotice {
        let (title, body): (String, String) = switch condition {
        case .agentDown: (
            "The agent is not running",
            "Sessions keep running in tmux, but the panel and Telegram cannot reach them. Open to start it."
        )
        case .fuse: (
            "The agent keeps crashing",
            facts.fuseNote.flatMap { $0.split(separator: "\n").first }.map { String($0.prefix(120)) }
                ?? "Clear and start it in Settings > Service."
        )
        case .coreUnreachable: (
            "Cannot reach " + (facts.serverHost ?? AppIdentity.builtInServer.host() ?? "the server"),
            "For \(failingMinutes(facts, now)) minutes: \(facts.coreDetail ?? "no answer"). "
                + "Sessions keep running here."
        )
        case .tokenRefused: (
            "The server refused this Mac",
            "Pair this Mac again in Settings > Connection."
        )
        case .watchdogGaveUp: (
            "The watchdog gave up",
            "Start the agent to reset it."
        )
        case .watchdogDown: (
            "The watchdog is not running",
            "Remote Start, Restart and Update from the panel do not work until it runs."
        )
        }
        let opens: SettingsTab = switch condition {
        case .coreUnreachable, .tokenRefused: .connection
        default: .agent
        }
        return HealthNotice(id: condition.rawValue, title: title, body: body, opens: opens)
    }

    public static let recoveredID = "recovered"

    public static func recovered(_ facts: HealthFacts) -> HealthNotice {
        HealthNotice(
            id: recoveredID,
            title: "The agent is back",
            body: "\(facts.machineName ?? "This Mac") is online again.",
            opens: .agent
        )
    }

    /// Sent in place of the seventh notice in an hour.
    public static let summary = HealthNotice(
        id: "summary", title: "More agent problems - open the app", body: "", opens: .agent
    )

    private static func failingMinutes(_ facts: HealthFacts, _ now: Date) -> Int {
        let seconds = facts.coreFailingSince.map { now.timeIntervalSince($0) } ?? HealthRules.coreFailingSeconds
        return max(Int(HealthRules.coreFailingSeconds / 60), Int(seconds / 60))
    }
}

/// Turns the raw conditions, step by step, into the few notices worth sending: each held for
/// its time, one per episode, the same id at most once per 30 min, at most six an hour, none
/// in a quiet time, and "back" only after a problem that was told.
public struct NoticeLimiter: Sendable {
    /// An episode ends when its condition has been clear this long.
    public static let episodeEndsAfter: TimeInterval = 120
    public static let sameIdEvery: TimeInterval = 30 * 60
    public static let perHour = 6
    public static let recoveredAfter: TimeInterval = 60
    public static let quietAfterWake: TimeInterval = 180
    public static let quietAfterOwner: TimeInterval = 120

    private struct Episode: Sendable {
        var since: Date
        var clearSince: Date?
        /// Told, or let go without telling; either way never again in this episode.
        var handled = false
    }

    private var episodes: [HealthCondition: Episode] = [:]
    /// Told problems whose end is still to be told; apart from the episodes, so an episode ends
    /// after its 2 min clear whether or not "back" could be sent yet.
    private var owedRecovery: Set<HealthCondition> = []
    private var lastShown: [HealthCondition: Date] = [:]
    private var sent: [Date] = []
    private var summaryAt: Date?
    private var quietUntil: Date?

    public init() {}

    /// Nothing is told before `until`; a problem that still holds then is told then.
    public mutating func quiet(until: Date) {
        quietUntil = max(quietUntil ?? until, until)
    }

    public mutating func ownerActed(at time: Date) {
        quiet(until: time.addingTimeInterval(Self.quietAfterOwner))
    }

    public mutating func step(
        raw: Set<HealthCondition>, now: Date, facts: HealthFacts = HealthFacts()
    ) -> [HealthNotice] {
        track(raw, now)
        if let quietUntil, now < quietUntil {
            return []
        }
        var notices: [HealthNotice] = []
        for condition in HealthCondition.allCases where raw.contains(condition) {
            guard var episode = episodes[condition], !episode.handled,
                  now.timeIntervalSince(episode.since) >= condition.hold
            else { continue }
            episode.handled = true
            let toldLately = lastShown[condition].map { now.timeIntervalSince($0) < Self.sameIdEvery } ?? false
            if !toldLately, let notice = admit(.problem(condition, facts: facts, now: now), now) {
                notices.append(notice)
                if notice != .summary {
                    lastShown[condition] = now
                    if condition.tellsRecovery {
                        owedRecovery.insert(condition)
                    }
                }
            }
            episodes[condition] = episode
        }
        if let notice = recovery(raw, now, facts) {
            notices.append(notice)
        }
        return notices
    }

    private mutating func track(_ raw: Set<HealthCondition>, _ now: Date) {
        for condition in HealthCondition.allCases {
            if raw.contains(condition) {
                guard var episode = episodes[condition] else {
                    episodes[condition] = Episode(since: now)
                    continue
                }
                if episode.clearSince != nil {
                    episode.clearSince = nil
                    // Cleared before its hold time: the hold starts over.
                    if !episode.handled {
                        episode.since = now
                    }
                }
                episodes[condition] = episode
            } else if var episode = episodes[condition] {
                let clearSince = episode.clearSince ?? now
                episode.clearSince = clearSince
                if now.timeIntervalSince(clearSince) >= Self.episodeEndsAfter {
                    episodes[condition] = nil
                } else {
                    episodes[condition] = episode
                }
            }
        }
    }

    /// "The agent is back" once every told problem has been clear for a minute and none
    /// holds; it is outside the 30 min rule.
    private mutating func recovery(_ raw: Set<HealthCondition>, _ now: Date, _ facts: HealthFacts) -> HealthNotice? {
        guard !owedRecovery.isEmpty, !raw.contains(where: \.tellsRecovery) else { return nil }
        // An ended episode has been clear for 2 min.
        let allClear = owedRecovery.allSatisfy { condition in
            episodes[condition]?.clearSince.map { now.timeIntervalSince($0) >= Self.recoveredAfter } ?? true
        }
        guard allClear else { return nil }
        owedRecovery = []
        return admit(.recovered(facts), now)
    }

    /// The notice, the summary in its place as the seventh in an hour, or nothing after that.
    private mutating func admit(_ notice: HealthNotice, _ now: Date) -> HealthNotice? {
        let hourAgo = now.addingTimeInterval(-3600)
        sent.removeAll { $0 <= hourAgo }
        if let summaryAt, summaryAt > hourAgo {
            return nil
        }
        guard sent.count < Self.perHour else {
            summaryAt = now
            return .summary
        }
        sent.append(now)
        return notice
    }
}
