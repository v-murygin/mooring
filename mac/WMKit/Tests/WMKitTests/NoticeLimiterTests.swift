import Foundation
import Testing
@testable import WMKit

struct NoticeLimiterTests {
    static let start = utc("2026-11-22T05:00:00Z")

    static func at(_ seconds: TimeInterval) -> Date {
        start.addingTimeInterval(seconds)
    }

    static func minutes(_ minutes: Double) -> TimeInterval {
        minutes * 60
    }

    /// Steps `limiter` every 30 s from `from` to `to` (both included) with the same raw set,
    /// and returns every notice it gave.
    static func run(
        _ limiter: inout NoticeLimiter, _ raw: Set<HealthCondition>, from: TimeInterval, to: TimeInterval
    ) -> [HealthNotice] {
        var notices: [HealthNotice] = []
        var time = from
        while time <= to {
            notices += limiter.step(raw: raw, now: at(time))
            time += 30
        }
        return notices
    }

    static func ids(_ notices: [HealthNotice]) -> [String] {
        notices.map(\.id)
    }

    @Test(arguments: [
        (HealthCondition.agentDown, 120.0),
        (.fuse, 0),
        (.coreUnreachable, 0),
        (.tokenRefused, 60),
        (.watchdogGaveUp, 0),
        (.watchdogDown, 180),
    ])
    func eachConditionWaitsItsHoldTime(condition: HealthCondition, hold: TimeInterval) {
        var limiter = NoticeLimiter()
        #expect(condition.hold == hold)
        if hold > 0 {
            #expect(limiter.step(raw: [condition], now: Self.at(0)).isEmpty)
            #expect(limiter.step(raw: [condition], now: Self.at(hold - 1)).isEmpty)
        }
        #expect(Self.ids(limiter.step(raw: [condition], now: Self.at(hold))) == [condition.rawValue])
    }

    @Test func aConditionThatClearsBeforeItsHoldStartsOver() {
        var limiter = NoticeLimiter()
        #expect(limiter.step(raw: [.agentDown], now: Self.at(0)).isEmpty)
        #expect(limiter.step(raw: [], now: Self.at(100)).isEmpty)
        #expect(limiter.step(raw: [.agentDown], now: Self.at(110)).isEmpty)
        #expect(limiter.step(raw: [.agentDown], now: Self.at(200)).isEmpty)
        #expect(Self.ids(limiter.step(raw: [.agentDown], now: Self.at(230))) == ["agent_down"])
    }

    @Test func oneNoticePerEpisode() {
        var limiter = NoticeLimiter()
        let notices = Self.run(&limiter, [.coreUnreachable], from: 0, to: Self.minutes(50))
        #expect(Self.ids(notices) == ["core_unreachable"])
    }

    @Test func anEpisodeEndsAfterTwoMinutesClear() {
        var limiter = NoticeLimiter()
        var notices = Self.run(&limiter, [.watchdogGaveUp], from: 0, to: Self.minutes(40))
        // Clear for 1 min: the same episode goes on.
        notices += Self.run(&limiter, [], from: Self.minutes(40.5), to: Self.minutes(41.5))
        notices += Self.run(&limiter, [.watchdogGaveUp], from: Self.minutes(42), to: Self.minutes(43))
        #expect(Self.ids(notices) == ["watchdog_gave_up"])
        // Clear for 2 min: the episode ends, and the next one is a new notice.
        notices += Self.run(&limiter, [], from: Self.minutes(43.5), to: Self.minutes(45.5))
        notices += Self.run(&limiter, [.watchdogGaveUp], from: Self.minutes(46), to: Self.minutes(47))
        #expect(Self.ids(notices) == ["watchdog_gave_up", "watchdog_gave_up"])
    }

    @Test func theSameIdAtMostOncePer30Minutes() {
        var limiter = NoticeLimiter()
        var notices = Self.run(&limiter, [.watchdogDown], from: 0, to: Self.minutes(4))
        notices += Self.run(&limiter, [], from: Self.minutes(4.5), to: Self.minutes(8))
        notices += Self.run(&limiter, [.watchdogDown], from: Self.minutes(8.5), to: Self.minutes(20))
        #expect(Self.ids(notices) == ["watchdog_down"])
        notices += Self.run(&limiter, [], from: Self.minutes(20.5), to: Self.minutes(24))
        notices += Self.run(&limiter, [.watchdogDown], from: Self.minutes(30), to: Self.minutes(36))
        #expect(Self.ids(notices) == ["watchdog_down", "watchdog_down"])
    }

    @Test func flappingNetworkGivesOneNotice() {
        var limiter = NoticeLimiter()
        var notices: [HealthNotice] = []
        // Unreachable, back for 3 min, unreachable again: six times in 30 min.
        for flap in 0..<6 {
            let base = Self.minutes(Double(flap) * 5)
            notices += Self.run(&limiter, [.coreUnreachable], from: base, to: base + Self.minutes(1.5))
            notices += Self.run(&limiter, [], from: base + Self.minutes(2), to: base + Self.minutes(4.5))
        }
        #expect(Self.ids(notices).filter { $0 == "core_unreachable" } == ["core_unreachable"])
    }

    @Test func sixAnHourThenOneSummary() {
        var limiter = NoticeLimiter()
        let all = Set(HealthCondition.allCases)
        var notices = Self.run(&limiter, all, from: 0, to: Self.minutes(3))
        #expect(notices.count == 6)
        // The recovered notice would be the seventh: the summary goes out instead.
        notices += Self.run(&limiter, [], from: Self.minutes(3.5), to: Self.minutes(5))
        #expect(notices.count == 7)
        #expect(notices.last == HealthNotice.summary)
        // Then nothing until the hour has passed.
        notices += Self.run(&limiter, [], from: Self.minutes(5.5), to: Self.minutes(39.5))
        notices += Self.run(&limiter, [.fuse], from: Self.minutes(40), to: Self.minutes(60))
        #expect(notices.count == 7)
        notices += Self.run(&limiter, [], from: Self.minutes(64), to: Self.minutes(67))
        notices += Self.run(&limiter, [.fuse], from: Self.minutes(68), to: Self.minutes(69))
        #expect(Self.ids(Array(notices.dropFirst(7))) == ["fuse"])
    }

    @Test func quietForThreeMinutesAfterWake() {
        var limiter = NoticeLimiter()
        limiter.quiet(until: Self.at(Self.minutes(3)))
        #expect(Self.run(&limiter, [.fuse], from: 0, to: Self.minutes(3) - 1).isEmpty)
        #expect(Self.ids(limiter.step(raw: [.fuse], now: Self.at(Self.minutes(3)))) == ["fuse"])
    }

    @Test func quietForThreeMinutesAfterLaunchAndAProblemGoneByThenSaysNothing() {
        var limiter = NoticeLimiter()
        limiter.quiet(until: Self.at(Self.minutes(3)))
        var notices = Self.run(&limiter, [.coreUnreachable], from: 0, to: Self.minutes(1))
        notices += Self.run(&limiter, [], from: Self.minutes(1.5), to: Self.minutes(10))
        #expect(notices.isEmpty)
    }

    @Test func quietTwoMinutesAfterAnOwnerAction() {
        var limiter = NoticeLimiter()
        limiter.ownerActed(at: Self.at(0))
        // A restart: the job is down for a moment, then the agent runs again.
        var notices = Self.run(&limiter, [.agentDown], from: 0, to: Self.minutes(1.5))
        notices += Self.run(&limiter, [], from: Self.minutes(2), to: Self.minutes(10))
        #expect(notices.isEmpty)
        // Still down once the quiet time is over: that is a problem.
        notices += Self.run(&limiter, [.watchdogGaveUp], from: Self.minutes(10), to: Self.minutes(10))
        #expect(Self.ids(notices) == ["watchdog_gave_up"])
    }

    @Test func aProblemThatOutlastsTheQuietTimeIsToldOnceItEnds() {
        var limiter = NoticeLimiter()
        limiter.ownerActed(at: Self.at(0))
        let notices = Self.run(&limiter, [.agentDown], from: 0, to: Self.minutes(5))
        #expect(Self.ids(notices) == ["agent_down"])
        #expect(notices.count == 1)
    }

    @Test func recoveredFollowsAShownEpisodeAfterAMinuteClear() {
        var limiter = NoticeLimiter()
        let facts = HealthFacts(machineName: "MacBook")
        var notices = Self.run(&limiter, [.tokenRefused], from: 0, to: Self.minutes(2))
        #expect(Self.ids(notices) == ["token_refused"])
        notices += limiter.step(raw: [], now: Self.at(Self.minutes(2.5)), facts: facts)
        notices += limiter.step(raw: [], now: Self.at(Self.minutes(3.4)), facts: facts)
        #expect(notices.count == 1)
        notices += limiter.step(raw: [], now: Self.at(Self.minutes(3.5)), facts: facts)
        #expect(Self.ids(notices) == ["token_refused", "recovered"])
        #expect(notices.last?.body == "MacBook is online again.")
        notices += Self.run(&limiter, [], from: Self.minutes(4), to: Self.minutes(10))
        #expect(notices.count == 2)
    }

    @Test func recoveredOnlyForAShownEpisode() {
        var limiter = NoticeLimiter()
        var notices = Self.run(&limiter, [.fuse], from: 0, to: 0)
        notices += Self.run(&limiter, [], from: Self.minutes(0.5), to: Self.minutes(4))
        #expect(Self.ids(notices) == ["fuse", "recovered"])
        // Within 30 min the second fuse is not shown, so its end is not told either.
        notices += Self.run(&limiter, [.fuse], from: Self.minutes(5), to: Self.minutes(6))
        notices += Self.run(&limiter, [], from: Self.minutes(6.5), to: Self.minutes(12))
        #expect(Self.ids(notices) == ["fuse", "recovered"])
    }

    @Test func recoveredIsOutsideThe30MinuteRule() {
        var limiter = NoticeLimiter()
        var notices = Self.run(&limiter, [.fuse], from: 0, to: 0)
        notices += Self.run(&limiter, [], from: Self.minutes(0.5), to: Self.minutes(4))
        notices += Self.run(&limiter, [.coreUnreachable], from: Self.minutes(10), to: Self.minutes(11))
        notices += Self.run(&limiter, [], from: Self.minutes(11.5), to: Self.minutes(15))
        #expect(Self.ids(notices) == ["fuse", "recovered", "core_unreachable", "recovered"])
    }

    @Test func recoveredWaitsUntilEveryShownProblemHasCleared() {
        var limiter = NoticeLimiter()
        var notices = Self.run(&limiter, [.fuse, .coreUnreachable], from: 0, to: 0)
        notices += Self.run(&limiter, [.coreUnreachable], from: Self.minutes(0.5), to: Self.minutes(5))
        #expect(Self.ids(notices) == ["fuse", "core_unreachable"])
        notices += Self.run(&limiter, [], from: Self.minutes(5.5), to: Self.minutes(8))
        #expect(Self.ids(notices) == ["fuse", "core_unreachable", "recovered"])
    }

    /// The server refuses for hours while the agent goes down, comes back, and goes down again
    /// long after: the second time is a new episode and is told.
    @Test func aRecoveryThatNeverComesDoesNotHideTheNextProblem() {
        var limiter = NoticeLimiter()
        var notices = Self.run(&limiter, [.tokenRefused], from: 0, to: Self.minutes(10))
        notices += Self.run(&limiter, [.tokenRefused, .agentDown], from: Self.minutes(10.5), to: Self.minutes(14))
        notices += Self.run(&limiter, [.tokenRefused], from: Self.minutes(14.5), to: Self.minutes(120))
        #expect(Self.ids(notices) == ["token_refused", "agent_down"])
        notices += Self.run(&limiter, [.tokenRefused, .agentDown], from: Self.minutes(120.5), to: Self.minutes(140))
        #expect(Self.ids(notices) == ["token_refused", "agent_down", "agent_down"])
        // Both clear: one "back" for everything told.
        notices += Self.run(&limiter, [], from: Self.minutes(140.5), to: Self.minutes(145))
        #expect(Self.ids(notices) == ["token_refused", "agent_down", "agent_down", "recovered"])
    }

    @Test func theWatchdogsConditionsTellNoRecovery() {
        var limiter = NoticeLimiter()
        var notices = Self.run(&limiter, [.watchdogGaveUp, .watchdogDown], from: 0, to: Self.minutes(3))
        notices += Self.run(&limiter, [], from: Self.minutes(3.5), to: Self.minutes(10))
        #expect(Self.ids(notices) == ["watchdog_gave_up", "watchdog_down"])
    }
}

/// Terminal: keeps the files it is asked to open.
@MainActor
final class RecordingTerminal: TerminalOpening {
    private(set) var opened: [URL] = []

    func open(_ file: URL) {
        opened.append(file)
    }
}

@MainActor
struct NoticeResponderRoutingTests {
    private let folder = TempFolder()
    private let cli = URL(fileURLWithPath: "/Users/owner/.local/bin/mooring")

    @Test func clickOnHandoffNoticeOpensTerminalFile() async throws {
        let terminal = RecordingTerminal()
        let folderURL = folder.url
        let mooring = cli
        var settings: [SettingsTab] = []
        let responder = NotificationResponder(
            onOpen: { settings.append($0) },
            onContinue: { id in
                _ = HandoffTerminalFile.open(sessionID: id, cli: mooring, in: folderURL, with: terminal)
            }
        )
        let userInfo = NotificationCenterPoster.request(for: HandoffNotices.notice(for: 40)).content.userInfo

        await responder.handle(userInfo: userInfo)

        #expect(terminal.opened.count == 1)
        let file = try #require(terminal.opened.first)
        #expect(file == folderURL.appending(path: "wm-continue-40.command"))
        #expect(try String(contentsOf: file, encoding: .utf8) == "#!/bin/zsh\nexec '/Users/owner/.local/bin/mooring' continue 40\n")
        #expect(settings.isEmpty)
    }

    @Test func aHealthNoticeStillOpensItsTab() async {
        let terminal = RecordingTerminal()
        var settings: [SettingsTab] = []
        let responder = NotificationResponder(
            onOpen: { settings.append($0) }, onContinue: { _ in terminal.open(URL(fileURLWithPath: "/x")) }
        )
        let notice = HealthNotice.problem(.tokenRefused, facts: HealthFacts(), now: Date())

        await responder.handle(userInfo: NotificationCenterPoster.request(for: notice).content.userInfo)

        #expect(settings == [.connection])
        #expect(terminal.opened.isEmpty)
    }

    @Test func aFailedWriteOpensNothingAndSaysWhy() {
        let terminal = RecordingTerminal()

        let failure = HandoffTerminalFile.open(sessionID: 0, cli: cli, in: folder.url, with: terminal)

        #expect(failure == "Open in Terminal failed: the command could not be written")
        #expect(terminal.opened.isEmpty)
    }
}
