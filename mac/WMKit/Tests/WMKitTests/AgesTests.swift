import Foundation
import Testing
import WMKit

struct AgesTests {
    private let now = utc("2026-11-22T15:50:00Z")
    private let newYork = TimeZone(identifier: "America/New_York")!

    @Test func secondsAgo() {
        #expect(Ages.ago(now.addingTimeInterval(-7), now: now) == "7 s ago")
        #expect(Ages.ago(now.addingTimeInterval(-59.9), now: now) == "59 s ago")
        #expect(Ages.ago(now.addingTimeInterval(3), now: now) == "0 s ago")
    }

    @Test func minutesHoursAndDays() {
        #expect(Ages.duration(from: now.addingTimeInterval(-12 * 60 - 30), to: now) == "12 min")
        #expect(Ages.duration(from: now.addingTimeInterval(-60), to: now) == "1 min")
        #expect(Ages.duration(from: now.addingTimeInterval(-3 * 3600 - 5), to: now) == "3 h")
        #expect(Ages.duration(from: now.addingTimeInterval(-2 * 86400), to: now) == "2 d")
        #expect(Ages.ago(now.addingTimeInterval(-90), now: now) == "1 min ago")
    }

    @Test func sinceAClockTimeInAFixedTimeZone() {
        let earlier = utc("2026-11-22T15:42:10Z")

        #expect(Ages.since(earlier, now: now, timeZone: newYork) == "since 10:42")
        #expect(Ages.clock(utc("2026-11-22T19:00:00Z"), timeZone: newYork) == "14:00")
    }

    @Test func sinceAnotherDayNamesTheDay() {
        let yesterday = utc("2026-11-21T15:42:10Z")

        #expect(Ages.since(yesterday, now: now, timeZone: newYork) == "since Nov 21, 10:42")
    }
}
