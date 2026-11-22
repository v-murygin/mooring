import Foundation
import Testing
import WMKit

struct MenuAgentItemsTests {
    private static func job(_ change: (inout [String: Any]) -> Void = { _ in }) throws -> JobState {
        try ContractFiles.decode(WmStatus.self, "wm-status-v1.json") { object in
            var jobs = object["jobs"] as! [String: Any]
            var agent = jobs["agent"] as! [String: Any]
            change(&agent)
            jobs["agent"] = agent
            object["jobs"] = jobs
        }.jobs.agent
    }

    private static func unanswered(_ job: inout [String: Any]) {
        for key in ["loaded", "running", "pid", "enabled"] { job[key] = NSNull() }
    }

    @Test func aRunningJobOffersStopAndRestart() throws {
        #expect(MenuAgentItems.evaluate(availability: .ready, job: try Self.job()) == .running)
    }

    @Test func aJobTheOwnerStoppedOffersStart() throws {
        let job = try Self.job {
            $0["enabled"] = false
            $0["loaded"] = false
            $0["running"] = false
            $0["pid"] = NSNull()
        }

        #expect(MenuAgentItems.evaluate(availability: .ready, job: job) == .stopped)
    }

    @Test func launchdThatDidNotAnswerOffersNoStartOnlyTryAgain() throws {
        let items = MenuAgentItems.evaluate(availability: .ready, job: try Self.job(Self.unanswered))

        #expect(items == .unknown("Agent: unknown - launchctl did not answer in time"))
    }

    @Test func nothingReadYetOffersNoStart() {
        #expect(MenuAgentItems.evaluate(availability: .unknown, job: nil) == .unknown("Agent: not read yet"))
    }

    @Test func aNewerContractStillTakesStartAndStop() throws {
        #expect(MenuAgentItems.evaluate(availability: .newerContract, job: nil) == .startStop)
        #expect(MenuAgentItems.evaluate(availability: .newerContract, job: try Self.job(Self.unanswered))
            == .startStop)
    }

    @Test func withoutWmCtlEverythingIsDimmed() throws {
        #expect(MenuAgentItems.evaluate(availability: .missing, job: nil) == .unavailable)
        #expect(MenuAgentItems.evaluate(availability: .preContract, job: nil) == .unavailable)
    }
}
