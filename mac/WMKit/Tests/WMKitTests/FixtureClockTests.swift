import Foundation
import Testing
import WMKit

struct FixtureClockTests {
    @Test func theClockFileBesideTheStateFolderIsTheTime() throws {
        let scenario = TempFolder()
        let state = scenario.file("state")
        try FileManager.default.createDirectory(at: state, withIntermediateDirectories: true)
        #expect(FixtureClock.read(stateDir: state) == nil)

        try "2026-11-22T05:01:14Z\n".write(to: scenario.file("clock"), atomically: true, encoding: .utf8)

        #expect(FixtureClock.read(stateDir: state) == utc("2026-11-22T05:01:14Z"))
    }

    @Test func aClockThatIsNotAUtcTimeIsIgnored() throws {
        let scenario = TempFolder()
        try "soon".write(to: scenario.file("clock"), atomically: true, encoding: .utf8)

        #expect(FixtureClock.read(stateDir: scenario.file("state")) == nil)
    }
}
