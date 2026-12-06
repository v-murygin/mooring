import Foundation
import Testing
@testable import WMKit

struct HandoffNoticesTests {
    private static let at = utc("2026-11-22T05:00:00Z")

    private static func row(_ id: Int) -> HandoffRow {
        HandoffRow(sessionId: id, at: at)
    }

    @Test func postsOncePerRecord() {
        let first = HandoffNotices.diff(previous: [], current: [Self.row(40), Self.row(41)], supported: true)
        #expect(first.post.map(\.id) == ["handoff-40", "handoff-41"])
        #expect(first.withdraw.isEmpty)
        #expect(first.post.map(\.continuesSession) == [40, 41])
        #expect(first.post[0].title == "Session 40 continues on this Mac")
        #expect(first.post[0].body == "Click to open it in Terminal.")

        let again = HandoffNotices.diff(previous: [40, 41], current: [Self.row(40), Self.row(41)], supported: true)
        #expect(again.post.isEmpty)
        #expect(again.withdraw.isEmpty)

        let one = HandoffNotices.diff(previous: [40], current: [Self.row(40), Self.row(41)], supported: true)
        #expect(one.post.map(\.id) == ["handoff-41"])
    }

    @Test func withdrawsWhenRecordGoes() {
        let gone = HandoffNotices.diff(previous: [40, 41], current: [Self.row(41)], supported: true)
        #expect(gone.post.isEmpty)
        #expect(gone.withdraw == ["handoff-40"])

        let none = HandoffNotices.diff(previous: [41, 40], current: [], supported: true)
        #expect(none.withdraw == ["handoff-40", "handoff-41"])
    }

    @Test func nothingWhenUnsupported() {
        let result = HandoffNotices.diff(previous: [], current: [Self.row(40)], supported: false)
        #expect(result.post.isEmpty)
        #expect(result.withdraw.isEmpty)

        // An agent that no longer lists `continue` takes its old notices back.
        let after = HandoffNotices.diff(previous: [40], current: [Self.row(40)], supported: false)
        #expect(after.post.isEmpty)
        #expect(after.withdraw == ["handoff-40"])
    }

    @Test func supportedMeansContinueIsListed() {
        #expect(HandoffNotices.supports(commands: ["join", "continue"]))
        #expect(!HandoffNotices.supports(commands: ["join", "continue later"]))
        #expect(!HandoffNotices.supports(commands: []))
    }

    @Test func aNoticeCarriesItsSessionThroughNotificationCenter() {
        let notice = HandoffNotices.notice(for: 40)
        let userInfo = NotificationCenterPoster.request(for: notice).content.userInfo
        #expect(NotificationCenterPoster.continuingSession(from: userInfo) == 40)
        #expect(NotificationCenterPoster.continuingSession(from: [:]) == nil)
        let health = HealthNotice.problem(.fuse, facts: HealthFacts(), now: Self.at)
        let healthInfo = NotificationCenterPoster.request(for: health).content.userInfo
        #expect(NotificationCenterPoster.continuingSession(from: healthInfo) == nil)
    }
}

final class FakeHandoffStore: HandoffNoticedStoring, @unchecked Sendable {
    var sessions: Set<Int>
    var saves = 0

    init(_ sessions: Set<Int> = []) {
        self.sessions = sessions
    }

    func load() -> Set<Int> { sessions }

    func save(_ sessions: Set<Int>) {
        self.sessions = sessions
        saves += 1
    }
}

@MainActor
struct HandoffNotifierTests {
    private static func status(_ wm: FakeWm) -> StatusStore {
        let client = WmClient(wm: wm.url, home: wm.folder.url, user: "owner", sshAuthSock: nil)
        return StatusStore(
            stateDir: wm.folder.url, client: client, now: { HealthNotifierTests.fixtureNow }, isAlive: { _ in true }
        )
    }

    @Test func postsAndWithdrawsOnEachReading() async throws {
        let wm = try FakeWm(answering: try Self.answer(handoffs: [40]))
        let status = Self.status(wm)
        let poster = RecordingPoster()
        let notifier = HandoffNotifier(status: status, poster: poster, store: FakeHandoffStore())

        await status.refresh()
        await notifier.evaluate()
        await notifier.evaluate()
        #expect(await poster.posted.map(\.id) == ["handoff-40"])

        try wm.answer(try Self.answer(handoffs: []))
        await status.refresh()
        await notifier.evaluate()
        #expect(await poster.withdrawn == ["handoff-40"])
        #expect(await poster.posted.count == 1)
    }

    @Test func aRecordStillOnDiskIsNotAnnouncedAgainAfterARelaunch() async throws {
        let wm = try FakeWm(answering: try Self.answer(handoffs: [40]))
        let status = Self.status(wm)
        await status.refresh()
        let store = FakeHandoffStore()

        let first = RecordingPoster()
        await HandoffNotifier(status: status, poster: first, store: store).evaluate()
        #expect(await first.posted.map(\.id) == ["handoff-40"])
        #expect(store.sessions == [40])

        let second = RecordingPoster()
        let relaunched = HandoffNotifier(status: status, poster: second, store: store)
        await relaunched.evaluate()
        #expect(await second.posted.isEmpty)
        #expect(await second.withdrawn.isEmpty)

        try wm.answer(try Self.answer(handoffs: []))
        await status.refresh()
        await relaunched.evaluate()
        #expect(await second.withdrawn == ["handoff-40"])
        #expect(store.sessions.isEmpty)
    }

    @Test func aGapInTheReadingsChangesNothing() async throws {
        let wm = try FakeWm(answering: try Self.answer(handoffs: [40]))
        let status = Self.status(wm)
        let poster = RecordingPoster()
        let store = FakeHandoffStore([40])
        let notifier = HandoffNotifier(status: status, poster: poster, store: store)

        // Before the first reading there is neither an agent nor a `wm status`.
        await notifier.evaluate()
        #expect(store.saves == 0)

        await status.refresh()
        await notifier.evaluate()
        let saves = store.saves

        // A `wm status` without an agent, and no state file: nothing is withdrawn or kept anew.
        var object = try ContractFiles.object("wm-status-v1.json")
        object["agent"] = nil
        try wm.answer(String(decoding: try ContractFiles.json(object), as: UTF8.self))
        await status.refresh()
        #expect(status.agent == nil && status.wm?.agent == nil)
        await notifier.evaluate()
        #expect(await poster.withdrawn.isEmpty)
        #expect(store.sessions == [40])
        #expect(store.saves == saves)

        // The agent is back with the same record: still no banner.
        try wm.answer(try Self.answer(handoffs: [40]))
        await status.refresh()
        await notifier.evaluate()
        #expect(await poster.posted.isEmpty)
    }

    private static func answer(handoffs: [Int]) throws -> String {
        var object = try ContractFiles.object("wm-status-v1.json")
        var agent = object["agent"] as! [String: Any]
        agent["handoffs"] = handoffs.map { ["session_id": $0, "at": "2026-11-22T05:00:00Z"] }
        object["agent"] = agent
        return String(decoding: try ContractFiles.json(object), as: UTF8.self)
    }
}
