import Foundation
import Testing
import UserNotifications
import WMKit

/// A notification center that keeps the requests it is given.
final class FakeCenter: NotificationRequestAdding, @unchecked Sendable {
    private(set) var requests: [UNNotificationRequest] = []
    private(set) var removed: [String] = []

    func removeDeliveredNotifications(withIdentifiers identifiers: [String]) {
        removed += identifiers
    }

    func add(_ request: UNNotificationRequest, withCompletionHandler completionHandler: (@Sendable (Error?) -> Void)?) {
        requests.append(request)
        completionHandler?(nil)
    }
}

/// A time the test moves forward by hand.
final class ManualClock: @unchecked Sendable {
    var now: Date

    init(_ now: Date) {
        self.now = now
    }

    func advance(_ seconds: TimeInterval) {
        now = now.addingTimeInterval(seconds)
    }
}

@MainActor
struct HealthNotifierTests {
    static let fixtureNow = utc("2026-11-22T05:01:14Z")

    /// A store over a temp state dir whose fake wm answers `wm status` with the contract's
    /// example, changed by `change`.
    static func store(_ change: (inout [String: Any]) -> Void = { _ in }) async throws -> (StatusStore, FakeWm) {
        var object = try ContractFiles.object("wm-status-v1.json")
        change(&object)
        let wm = try FakeWm(answering: String(decoding: try ContractFiles.json(object), as: UTF8.self))
        let client = WmClient(wm: wm.url, home: wm.folder.url, user: "owner", sshAuthSock: nil)
        let status = StatusStore(
            stateDir: wm.folder.url, client: client, now: { Self.fixtureNow }, isAlive: { _ in true }
        )
        await status.refresh()
        return (status, wm)
    }

    static func stopped(_ object: inout [String: Any]) {
        HealthRulesTests.job("agent", &object) {
            $0["loaded"] = false
            $0["running"] = false
            $0["pid"] = NSNull()
        }
    }

    @Test func theCenterGetsTheNoticeWithSoundOffAndOneThreadPerId() async {
        let center = FakeCenter()
        let poster = NotificationCenterPoster(center: center)
        let fuse = HealthNotice.problem(.fuse, facts: HealthFacts(fuseNote: "5 crashes"), now: Self.fixtureNow)
        let back = HealthNotice.recovered(HealthFacts(machineName: "MacBook"))
        await poster.post(fuse)
        await poster.post(back)
        await poster.post(fuse)
        #expect(center.requests.count == 3)
        for (request, notice) in zip(center.requests, [fuse, back, fuse]) {
            #expect(request.identifier == notice.id)
            #expect(request.content.threadIdentifier == notice.id)
            #expect(request.content.sound == nil)
            #expect(request.content.title == notice.title)
            #expect(request.content.body == notice.body)
        }
        #expect(Set(center.requests.map(\.content.threadIdentifier)) == ["fuse", "recovered"])
    }

    @Test func theAgentIsBackTakesTheProblemsOutOfNotificationCenter() async throws {
        let (status, wm) = try await Self.store(Self.stopped)
        let clock = ManualClock(Self.fixtureNow)
        let poster = RecordingPoster()
        let notifier = HealthNotifier(
            status: status, poster: poster, limiterClock: { clock.now }, onOpen: { _ in }
        )
        await notifier.evaluate()
        clock.advance(180)
        await notifier.evaluate()
        try wm.answer(String(decoding: try ContractFiles.data("wm-status-v1.json"), as: UTF8.self))
        await status.refresh()
        await notifier.evaluate()
        #expect(await poster.withdrawn.isEmpty)
        clock.advance(60)
        await notifier.evaluate()
        #expect(await poster.posted.map(\.id) == ["agent_down", "recovered"])
        #expect(await poster.withdrawn == ["agent_down", "fuse", "core_unreachable", "token_refused"])
        let center = FakeCenter()
        await NotificationCenterPoster(center: center).withdraw(["agent_down"])
        #expect(center.removed == ["agent_down"])
        _ = wm
    }

    @Test func aClickOpensAgentOrConnectionForCoreAndToken() async throws {
        let (status, wm) = try await Self.store()
        var opened: [SettingsTab] = []
        let notifier = HealthNotifier(
            status: status, poster: RecordingPoster(), limiterClock: { Self.fixtureNow },
            onOpen: { opened.append($0) }
        )
        let expected: [(HealthCondition, SettingsTab)] = [
            (.agentDown, .agent), (.fuse, .agent), (.coreUnreachable, .connection),
            (.tokenRefused, .connection), (.watchdogGaveUp, .agent), (.watchdogDown, .agent),
        ]
        for (condition, tab) in expected {
            let notice = HealthNotice.problem(condition, facts: HealthFacts(), now: Self.fixtureNow)
            #expect(notice.opens == tab)
            notifier.open(userInfo: NotificationCenterPoster.request(for: notice).content.userInfo)
        }
        notifier.open(userInfo: NotificationCenterPoster.request(for: .summary).content.userInfo)
        notifier.open(userInfo: [:])
        #expect(opened == expected.map(\.1) + [.agent, .agent])
        _ = wm
    }

    @Test func aStoppedJobIsToldOnceTheLaunchQuietIsOver() async throws {
        let (status, wm) = try await Self.store(Self.stopped)
        let clock = ManualClock(Self.fixtureNow)
        let poster = RecordingPoster()
        let notifier = HealthNotifier(
            status: status, poster: poster, limiterClock: { clock.now }, onOpen: { _ in }
        )
        await notifier.evaluate()
        clock.advance(179)
        await notifier.evaluate()
        #expect(await poster.posted.isEmpty)
        clock.advance(1)
        await notifier.evaluate()
        #expect(await poster.posted.map(\.id) == ["agent_down"])
        _ = wm
    }

    @Test func aWakeIsQuietForThreeMinutes() async throws {
        let (status, wm) = try await Self.store {
            $0["fuse"] = ["tripped": true, "since": NSNull(), "note": "5 crashes in 10 min\nmore"]
        }
        let clock = ManualClock(Self.fixtureNow.addingTimeInterval(3600))
        let poster = RecordingPoster()
        let notifier = HealthNotifier(
            status: status, poster: poster, limiterClock: { clock.now }, onOpen: { _ in }
        )
        clock.advance(200)
        notifier.deviceWoke()
        await notifier.evaluate()
        clock.advance(170)
        await notifier.evaluate()
        #expect(await poster.posted.isEmpty)
        clock.advance(10)
        await notifier.evaluate()
        let posted = await poster.posted
        #expect(posted.map(\.id) == ["fuse"])
        #expect(posted.first?.body == "5 crashes in 10 min")
        _ = wm
    }

    @Test func anOwnerActionFromTheAppIsQuietForTwoMinutes() async throws {
        let (status, wm) = try await Self.store(Self.stopped)
        let clock = ManualClock(Self.fixtureNow)
        let poster = RecordingPoster()
        let notifier = HealthNotifier(
            status: status, poster: poster, limiterClock: { clock.now }, onOpen: { _ in }
        )
        clock.advance(170)
        status.noteOwnerAction()
        await notifier.evaluate()
        clock.advance(100)
        await notifier.evaluate()
        #expect(await poster.posted.isEmpty)
        clock.advance(20)
        await notifier.evaluate()
        #expect(await poster.posted.map(\.id) == ["agent_down"])
        _ = wm
    }

    @Test func nothingIsPostedWhileTheOwnerTurnedNoticesOff() async throws {
        let (status, wm) = try await Self.store(Self.stopped)
        let clock = ManualClock(Self.fixtureNow)
        let poster = RecordingPoster()
        var enabled = false
        let notifier = HealthNotifier(
            status: status, poster: poster, limiterClock: { clock.now }, onOpen: { _ in },
            isEnabled: { enabled }
        )
        await notifier.evaluate()
        clock.advance(600)
        await notifier.evaluate()
        #expect(await poster.posted.isEmpty)
        enabled = true
        clock.advance(600)
        await notifier.evaluate()
        #expect(await poster.posted.isEmpty)
        _ = wm
    }

    @Test func aStatusChangeIsEvaluatedOnItsOwn() async throws {
        let (status, wm) = try await Self.store()
        let clock = ManualClock(Self.fixtureNow.addingTimeInterval(600))
        let poster = RecordingPoster()
        let notifier = HealthNotifier(
            status: status, poster: poster, limiterClock: { clock.now }, onOpen: { _ in }
        )
        notifier.start()
        defer { notifier.stop() }
        for _ in 0..<6 {                         // the ticks of the launch quiet time
            clock.advance(30)
            await notifier.evaluate()
        }
        var object = try ContractFiles.object("wm-status-v1.json")
        object["fuse"] = ["tripped": true, "since": NSNull(), "note": "5 crashes"]
        try wm.answer(String(decoding: try ContractFiles.json(object), as: UTF8.self))
        await status.refresh()
        var posted: [HealthNotice] = []
        let deadline = ContinuousClock.now + .seconds(3)
        while posted.isEmpty, ContinuousClock.now < deadline {
            try? await Task.sleep(for: .milliseconds(20))
            posted = await poster.posted
        }
        #expect(posted.map(\.id) == ["fuse"])
    }

    @Test func theNoticeTextsAreTheOnesTheOwnerReads() {
        let facts = HealthFacts(
            machineName: "MacBook", serverHost: "agents.murygin.app",
            coreDetail: "ConnectError: timed out", coreFailingSince: Self.fixtureNow.addingTimeInterval(-420),
            fuseNote: String(repeating: "n", count: 200) + "\nsecond line"
        )
        func notice(_ condition: HealthCondition) -> HealthNotice {
            HealthNotice.problem(condition, facts: facts, now: Self.fixtureNow)
        }
        #expect(notice(.agentDown).title == "The agent is not running")
        #expect(notice(.agentDown).body
            == "Sessions keep running in tmux, but the panel and Telegram cannot reach them. Open to start it.")
        #expect(notice(.fuse).title == "The agent keeps crashing")
        #expect(notice(.fuse).body == String(repeating: "n", count: 120))
        #expect(notice(.coreUnreachable).title == "Cannot reach agents.murygin.app")
        #expect(notice(.coreUnreachable).body
            == "For 7 minutes: ConnectError: timed out. Sessions keep running here.")
        #expect(notice(.tokenRefused).title == "The server refused this Mac")
        #expect(notice(.tokenRefused).body == "Pair this Mac again in Settings > Connection.")
        #expect(notice(.watchdogGaveUp).title == "The watchdog gave up")
        #expect(notice(.watchdogGaveUp).body == "Start the agent to reset it.")
        #expect(notice(.watchdogDown).title == "The watchdog is not running")
        #expect(notice(.watchdogDown).body
            == "Remote Start, Restart and Update from the panel do not work until it runs.")
        #expect(HealthNotice.recovered(facts).title == "The agent is back")
        #expect(HealthNotice.recovered(HealthFacts()).body == "This Mac is online again.")
        #expect(HealthNotice.summary.title == "More agent problems - open the app")
    }

    @Test func aChangeAfterAGapLongerThanTwoTicksIsAWake() async throws {
        let (status, wm) = try await Self.store()
        let clock = ManualClock(Self.fixtureNow.addingTimeInterval(3600))
        let poster = RecordingPoster()
        let notifier = HealthNotifier(
            status: status, poster: poster, limiterClock: { clock.now }, onOpen: { _ in }
        )
        clock.advance(NoticeLimiter.quietAfterWake + 1)
        await notifier.evaluate()                // healthy, the launch quiet time over
        var object = try ContractFiles.object("wm-status-v1.json")
        object["fuse"] = ["tripped": true, "since": NSNull(), "note": "5 crashes"]
        try wm.answer(String(decoding: try ContractFiles.json(object), as: UTF8.self))
        await status.refresh()
        clock.advance(2 * HealthNotifier.tickSeconds + 1)
        await notifier.evaluate(afterChange: true)   // the Mac slept: a wake, quiet
        for _ in 0..<5 {
            clock.advance(HealthNotifier.tickSeconds)
            await notifier.evaluate()
        }
        #expect(await poster.posted.isEmpty)
        clock.advance(HealthNotifier.tickSeconds + 1)
        await notifier.evaluate()
        #expect(await poster.posted.map(\.id) == ["fuse"])
    }

    @Test func aChangeATickAfterTheLastPassIsToldAtOnce() async throws {
        let (status, wm) = try await Self.store()
        let clock = ManualClock(Self.fixtureNow.addingTimeInterval(3600))
        let poster = RecordingPoster()
        let notifier = HealthNotifier(
            status: status, poster: poster, limiterClock: { clock.now }, onOpen: { _ in }
        )
        clock.advance(NoticeLimiter.quietAfterWake + 1)
        await notifier.evaluate()
        var object = try ContractFiles.object("wm-status-v1.json")
        object["fuse"] = ["tripped": true, "since": NSNull(), "note": "5 crashes"]
        try wm.answer(String(decoding: try ContractFiles.json(object), as: UTF8.self))
        await status.refresh()
        clock.advance(HealthNotifier.tickSeconds)
        await notifier.evaluate(afterChange: true)
        #expect(await poster.posted.map(\.id) == ["fuse"])
    }
}
