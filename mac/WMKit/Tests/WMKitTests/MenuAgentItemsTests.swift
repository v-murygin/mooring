import Foundation
import Testing
import WMKit

struct MenuAgentItemsTests {
    private static func wm(_ change: (inout [String: Any]) -> Void = { _ in }) throws -> WmStatus {
        try ContractFiles.decode(WmStatus.self, "wm-status-v1.json") { object in
            var jobs = object["jobs"] as! [String: Any]
            var agent = jobs["agent"] as! [String: Any]
            change(&agent)
            jobs["agent"] = agent
            object["jobs"] = jobs
        }
    }

    private static func watchdog(loaded: Bool?, enabled: Bool?) throws -> WatchdogStatus {
        try ContractFiles.decode(WatchdogStatus.self, "watchdog-v1.json") { object in
            var agent = object["agent"] as! [String: Any]
            agent["loaded"] = loaded ?? NSNull()
            agent["enabled"] = enabled ?? NSNull()
            object["agent"] = agent
        }
    }

    private static func unanswered(_ job: inout [String: Any]) {
        for key in ["loaded", "running", "pid", "enabled"] { job[key] = NSNull() }
    }

    /// The example watchdog file was written 4 s before this.
    private static let now = utc("2026-11-22T05:01:14Z")

    private static func items(
        _ availability: WmAvailability, _ wm: WmStatus?, _ watchdog: WatchdogStatus? = nil, now: Date = now
    ) -> MenuAgentItems {
        MenuAgentItems.evaluate(availability: availability, wm: wm, watchdog: watchdog, now: now)
    }

    @Test func aRunningJobOffersStopAndRestart() throws {
        #expect(Self.items(.ready, try Self.wm()) == .running)
    }

    @Test func aJobTheOwnerStoppedOffersStart() throws {
        let wm = try Self.wm {
            $0["enabled"] = false
            $0["loaded"] = false
            $0["running"] = false
            $0["pid"] = NSNull()
        }

        #expect(Self.items(.ready, wm) == .stopped)
    }

    @Test func launchdThatAnsweredNobodyOffersNoStartOnlyTryAgain() throws {
        let wm = try Self.wm(Self.unanswered)

        #expect(Self.items(.ready, wm) == .unknown)
        #expect(Self.items(.ready, wm, try Self.watchdog(loaded: nil, enabled: nil)) == .unknown)
        #expect(MenuAgentItems.unknownLine == "Agent state unknown - launchctl did not answer in time")
    }

    /// The banner, the header and the items read the same job: wm's, else the watchdog's last pass.
    @Test func launchdSilentForWmFallsBackToTheWatchdogsReading() throws {
        let wm = try Self.wm(Self.unanswered)

        #expect(Self.items(.ready, wm, try Self.watchdog(loaded: true, enabled: true)) == .running)
        #expect(Self.items(.ready, wm, try Self.watchdog(loaded: false, enabled: true)) == .stopped)
    }

    @Test func aStaleWatchdogReadingOffersNoStartOnlyTryAgain() throws {
        let wm = try Self.wm(Self.unanswered)
        let watchdog = try Self.watchdog(loaded: true, enabled: true)

        #expect(Self.items(.ready, wm, watchdog, now: utc("2026-11-22T05:02:10Z")) == .running)
        #expect(Self.items(.ready, wm, watchdog, now: utc("2026-11-22T05:02:11Z")) == .unknown)
    }

    @Test func nothingReadYetDimsStartStopAndRestart() {
        #expect(Self.items(.unknown, nil) == .unavailable)
        #expect(Self.items(.ready, nil) == .unavailable)
    }

    @Test func aNewerContractStillTakesStartAndStop() throws {
        #expect(Self.items(.newerContract, nil) == .startStop)
        #expect(Self.items(.newerContract, try Self.wm(Self.unanswered)) == .startStop)
    }

    @Test func withoutWmCtlEverythingIsDimmed() {
        #expect(Self.items(.missing, nil) == .unavailable)
        #expect(Self.items(.preContract, nil) == .unavailable)
    }
}
