import Foundation
import Testing
import WMKit

struct MenuStateTests {
    static let now = utc("2026-11-22T05:01:14Z")

    /// The contract's example files, with `change` applied to each document's JSON first.
    struct Scene {
        var availability: WmAvailability = .ready
        var agentFile: AgentFileState = .fresh
        var ctlRunning: CtlAction?
        var lastOwnerAction: Date?
        var agent: (inout [String: Any]) -> Void = { _ in }
        var wm: (inout [String: Any]) -> Void = { _ in }
        var watchdog: (inout [String: Any]) -> Void = { _ in }
        var fileMissingSince: Date?
        /// The fixtures' agent and wm are 0.5.0.
        var app = SemVer(0, 5, 0)
        var noWm = false
        var noAgent = false
        var noWatchdog = false

        func state() throws -> MenuState {
            func load<T: Decodable>(_ type: T.Type, _ name: String, _ change: (inout [String: Any]) -> Void)
                throws -> T
            {
                var object = try ContractFiles.object(name)
                change(&object)
                return try ContractDecoder.make().decode(T.self, from: ContractFiles.json(object))
            }
            return MenuStateRule.evaluate(MenuStateInput(
                availability: availability,
                agentFile: agentFile,
                agent: noAgent ? nil : try load(AgentStatus.self, "status-v1.json", agent),
                watchdog: noWatchdog ? nil : try load(WatchdogStatus.self, "watchdog-v1.json", watchdog),
                wm: noWm ? nil : try load(WmStatus.self, "wm-status-v1.json", wm),
                ctlRunning: ctlRunning,
                lastOwnerAction: lastOwnerAction,
                fileMissingSince: fileMissingSince,
                app: app,
                now: MenuStateTests.now
            ))
        }
    }

    private static func setJob(_ object: inout [String: Any], _ change: (inout [String: Any]) -> Void) {
        var jobs = object["jobs"] as! [String: Any]
        var agent = jobs["agent"] as! [String: Any]
        change(&agent)
        jobs["agent"] = agent
        object["jobs"] = jobs
    }

    private static func setCore(_ object: inout [String: Any], _ change: (inout [String: Any]) -> Void) {
        var core = object["core"] as! [String: Any]
        change(&core)
        object["core"] = core
    }

    private static func stopped(_ object: inout [String: Any]) {
        setJob(&object) {
            $0["enabled"] = false
            $0["loaded"] = false
            $0["running"] = false
            $0["pid"] = NSNull()
        }
    }

    /// launchctl did not answer in time: `wm status` knows nothing of the job, and the
    /// agent has been silent for ten minutes.
    private static func unanswered(_ object: inout [String: Any]) {
        setJob(&object) {
            for key in ["loaded", "running", "pid", "enabled"] { $0[key] = NSNull() }
        }
        object["alive_age_seconds"] = 600
    }

    private static func setProbe(_ object: inout [String: Any], _ change: (inout [String: Any]) -> Void) {
        var agent = object["agent"] as! [String: Any]
        change(&agent)
        object["agent"] = agent
    }

    private static func notRunning(_ object: inout [String: Any]) {
        setJob(&object) {
            $0["running"] = false
            $0["pid"] = NSNull()
        }
        object["alive_age_seconds"] = 90
    }

    // MARK: the six states

    @Test func healthyFixtureWaitsForTheOwner() throws {
        #expect(try Scene().state() == .waiting(1))
    }

    @Test func idleWhenNothingRuns() throws {
        var scene = Scene()
        scene.agent = { $0["sessions_live"] = 0; $0["sessions_waiting"] = 0 }
        #expect(try scene.state() == .idle)
    }

    @Test func activeWhenSessionsRun() throws {
        var scene = Scene()
        scene.agent = { $0["sessions_live"] = 3; $0["sessions_waiting"] = 0 }
        #expect(try scene.state() == .active(3))
    }

    @Test func waitingBeatsActive() throws {
        var scene = Scene()
        scene.agent = { $0["sessions_live"] = 3; $0["sessions_waiting"] = 2 }
        #expect(try scene.state() == .waiting(2))
    }

    @Test func disabledJobIsStoppedNotAProblem() throws {
        var scene = Scene()
        scene.agentFile = .stopped
        scene.noAgent = true
        scene.wm = Self.stopped
        #expect(try scene.state() == .stopped)
    }

    @Test func stoppedWithoutWmFallsBackOnTheWatchdogsReading() throws {
        var scene = Scene()
        scene.agentFile = .stopped
        scene.noAgent = true
        scene.noWm = true
        scene.watchdog = {
            var agent = $0["agent"] as! [String: Any]
            agent["enabled"] = false
            agent["running"] = false
            $0["agent"] = agent
        }
        #expect(try scene.state() == .stopped)
    }

    // MARK: disconnected

    @Test func coreDownIsDisconnectedNotProblem() throws {
        var scene = Scene()
        scene.agent = { Self.setCore(&$0) {
            $0["failing_since"] = "2026-11-22T04:58:00Z"
            $0["reason"] = "unreachable"
        } }
        #expect(try scene.state() == .disconnected)
    }

    @Test func aCoreThatIsSlowForUnderAMinuteChangesNothing() throws {
        var scene = Scene()
        scene.agent = { Self.setCore(&$0) {
            $0["failing_since"] = "2026-11-22T05:00:30Z"
            $0["reason"] = "unreachable"
        } }
        #expect(try scene.state() == .waiting(1))
    }

    @Test func aFailureOfExactlySixtySecondsIsNotYetDisconnected() throws {
        var scene = Scene()
        scene.agent = { Self.setCore(&$0) {
            $0["failing_since"] = "2026-11-22T05:00:14Z"
            $0["reason"] = "unreachable"
        } }
        #expect(try scene.state() == .waiting(1))
    }

    @Test func refusedIsDisconnectedAtOnce() throws {
        var scene = Scene()
        scene.agent = { Self.setCore(&$0) {
            $0["failing_since"] = "2026-11-22T05:01:10Z"
            $0["reason"] = "refused"
        } }
        #expect(try scene.state() == .disconnected)
    }

    @Test func httpErrorsFromCoreAreNotRefusedAndWaitSixtySeconds() throws {
        var scene = Scene()
        scene.agent = { Self.setCore(&$0) {
            $0["failing_since"] = "2026-11-22T05:01:00Z"
            $0["reason"] = "http_503"
        } }
        #expect(try scene.state() == .waiting(1))
    }

    @Test func disconnectedBeatsWaiting() throws {
        var scene = Scene()
        scene.agent = {
            Self.setCore(&$0) { $0["failing_since"] = "2026-11-22T04:58:00Z"; $0["reason"] = "unreachable" }
            $0["sessions_waiting"] = 1
        }
        #expect(try scene.state() == .disconnected)
    }

    // MARK: problems, one by one

    @Test(arguments: [
        (WmAvailability.missing, MenuProblem.wmMissing),
        (.preContract, .agentTooOld),
        (.newerContract, .appTooOld),
    ])
    func availabilityProblems(availability: WmAvailability, problem: MenuProblem) throws {
        var scene = Scene()
        scene.availability = availability
        scene.noWm = true
        scene.noAgent = true
        scene.agentFile = .unknown
        #expect(try scene.state() == .problem(problem))
    }

    @Test func anAgentWithTheContractButOlderThanTheAppIsTooOld() throws {
        var scene = Scene()
        scene.app = SemVer(0, 5, 1)
        #expect(try scene.state() == .problem(.agentTooOld))
    }

    @Test func anAgentNewerThanTheAppIsNoProblem() throws {
        var scene = Scene()
        scene.app = SemVer(0, 4, 1)
        #expect(try scene.state() == .waiting(1))
    }

    @Test func notPaired() throws {
        var scene = Scene()
        scene.wm = { $0["paired"] = false }
        #expect(try scene.state() == .problem(.notPaired))
    }

    @Test func aTrippedFuse() throws {
        var scene = Scene()
        scene.wm = { $0["fuse"] = ["tripped": true, "since": "2026-11-22T05:00:00Z", "note": "boom"] }
        #expect(try scene.state() == .problem(.crashLoop))
    }

    @Test func theWatchdogsCrashloopFlagAloneIsAFuse() throws {
        var scene = Scene()
        scene.noWm = true
        scene.watchdog = {
            var agent = $0["agent"] as! [String: Any]
            agent["crashloop"] = true
            $0["agent"] = agent
        }
        #expect(try scene.state() == .problem(.crashLoop))
    }

    @Test func anEnabledJobWithNoPidForOverAMinute() throws {
        var scene = Scene()
        scene.agentFile = .stopped
        scene.noAgent = true
        scene.wm = Self.notRunning
        #expect(try scene.state() == .problem(.agentNotRunning))
    }

    @Test func anEnabledJobThatIsNotLoadedForOverAMinute() throws {
        var scene = Scene()
        scene.agentFile = .stopped
        scene.noAgent = true
        scene.wm = {
            Self.setJob(&$0) { $0["loaded"] = false; $0["running"] = false; $0["pid"] = NSNull() }
            $0["alive_age_seconds"] = 61
        }
        #expect(try scene.state() == .problem(.agentNotRunning))
    }

    // MARK: launchd did not answer in time

    @Test func anUnknownJobIsNeitherStoppedNorAProblem() throws {
        var scene = Scene()
        scene.wm = Self.unanswered
        #expect(try scene.state() == .waiting(1))
        scene.noWatchdog = true
        #expect(try scene.state() == .waiting(1))
        scene.noWatchdog = false
        scene.watchdog = { Self.setProbe(&$0) {
            for key in ["loaded", "running", "pid", "enabled"] { $0[key] = NSNull() }
        } }
        #expect(try scene.state() == .waiting(1))
    }

    @Test func anUnknownJobFallsBackOnTheWatchdogsReading() throws {
        var scene = Scene()
        scene.agentFile = .stopped
        scene.noAgent = true
        scene.wm = Self.unanswered
        scene.watchdog = { Self.setProbe(&$0) {
            $0["running"] = false
            $0["pid"] = NSNull()
            $0["alive_age_seconds"] = 90
        } }
        #expect(try scene.state() == .problem(.agentNotRunning))
        scene.watchdog = { Self.setProbe(&$0) {
            $0["enabled"] = false
            $0["running"] = false
            $0["pid"] = NSNull()
        } }
        #expect(try scene.state() == .stopped)
    }

    @Test func theFallbackKeepsTheFresherAliveAgeOfWmStatus() throws {
        var scene = Scene()
        scene.agentFile = .stopped
        scene.noAgent = true
        scene.wm = {
            Self.unanswered(&$0)
            $0["alive_age_seconds"] = 3
        }
        scene.watchdog = { Self.setProbe(&$0) {
            $0["running"] = false
            $0["pid"] = NSNull()
            $0["alive_age_seconds"] = 90
        } }
        #expect(try scene.state() != .problem(.agentNotRunning))
    }

    @Test func aJobWithAnUnknownEnabledFallsBackOnTheWatchdogsReading() throws {
        var scene = Scene()
        scene.agentFile = .stopped
        scene.noAgent = true
        scene.wm = {
            Self.notRunning(&$0)
            Self.setJob(&$0) { $0["enabled"] = NSNull() }
        }
        scene.watchdog = { Self.setProbe(&$0) {
            $0["running"] = false
            $0["pid"] = NSNull()
            $0["alive_age_seconds"] = 90
        } }
        #expect(try scene.state() == .problem(.agentNotRunning))
    }

    @Test func aJobDownForUnderAMinuteIsNotYetAProblem() throws {
        var scene = Scene()
        scene.agentFile = .stopped
        scene.noAgent = true
        scene.wm = {
            Self.notRunning(&$0)
            $0["alive_age_seconds"] = 20
        }
        #expect(try scene.state() == .idle)
    }

    @Test func aStartTheOwnerJustAskedForIsGivenAMinute() throws {
        var scene = Scene()
        scene.agentFile = .stopped
        scene.noAgent = true
        scene.wm = Self.notRunning
        scene.lastOwnerAction = Self.now.addingTimeInterval(-20)
        #expect(try scene.state() == .idle)
        scene.lastOwnerAction = Self.now.addingTimeInterval(-61)
        #expect(try scene.state() == .problem(.agentNotRunning))
    }

    @Test func aStatusFileOlderThanThirtySecondsWhileThePidRuns() throws {
        var scene = Scene()
        scene.agentFile = .stale(seconds: 54)
        #expect(try scene.state() == .problem(.statusStale))
    }

    @Test func aStatusFileMissingWhileLaunchdRunsTheAgent() throws {
        var scene = Scene()
        scene.agentFile = .missing
        scene.noAgent = true
        scene.fileMissingSince = Self.now.addingTimeInterval(-31)
        #expect(try scene.state() == .problem(.statusMissing))
    }

    @Test func aFileGoneForUnderThirtySecondsIsAStopOrARestartOnItsWay() throws {
        var scene = Scene()
        scene.agentFile = .missing
        scene.noAgent = true
        scene.fileMissingSince = Self.now.addingTimeInterval(-5)
        #expect(try scene.state() == .idle)
        scene.fileMissingSince = Self.now.addingTimeInterval(-30)
        #expect(try scene.state() == .idle)
    }

    @Test func anUnreadableStatusFile() throws {
        var scene = Scene()
        scene.agentFile = .unreadable
        scene.noAgent = true
        #expect(try scene.state() == .problem(.statusUnreadable))
    }

    @Test func aStatusFileOfANewerContractMeansTheAppIsTooOld() throws {
        var scene = Scene()
        scene.agentFile = .newerContract
        scene.noAgent = true
        #expect(try scene.state() == .problem(.appTooOld))
    }

    @Test func stuckThreads() throws {
        var scene = Scene()
        scene.agent = { $0["stuck"] = ["panel"] }
        #expect(try scene.state() == .problem(.stuck))
    }

    @Test func wmSayingNotTrippedWinsOverTheWatchdogsCrashloopFlag() throws {
        var scene = Scene()
        scene.watchdog = {
            var agent = $0["agent"] as! [String: Any]
            agent["crashloop"] = true
            $0["agent"] = agent
        }
        #expect(try scene.state() == .waiting(1))
    }

    @Test func aDeadPidInTheFileOfARunningJobIsAnAgentOnItsWayUp() throws {
        var scene = Scene()
        scene.agentFile = .stopped
        #expect(try scene.state() == .idle)
    }

    // MARK: priority when several hold

    @Test func availabilityBeatsEveryOtherProblem() throws {
        var scene = Scene()
        scene.availability = .missing
        scene.agentFile = .stale(seconds: 99)
        scene.wm = {
            $0["paired"] = false
            $0["fuse"] = ["tripped": true, "since": NSNull(), "note": NSNull()]
        }
        #expect(try scene.state() == .problem(.wmMissing))
    }

    @Test func availabilityBeatsTheAgentFile() throws {
        var scene = Scene()
        scene.availability = .preContract
        scene.agentFile = .unreadable
        scene.noAgent = true
        #expect(try scene.state() == .problem(.agentTooOld))
    }

    @Test func problemOrderBelowAvailability() throws {
        var scene = Scene()
        scene.agentFile = .stale(seconds: 99)
        scene.agent = { $0["stuck"] = ["panel"] }
        scene.wm = {
            $0["paired"] = false
            $0["fuse"] = ["tripped": true, "since": NSNull(), "note": NSNull()]
            Self.notRunning(&$0)
        }
        #expect(try scene.state() == .problem(.notPaired))
        scene.wm = {
            $0["fuse"] = ["tripped": true, "since": NSNull(), "note": NSNull()]
            Self.notRunning(&$0)
        }
        #expect(try scene.state() == .problem(.crashLoop))
        scene.wm = Self.notRunning
        #expect(try scene.state() == .problem(.agentNotRunning))
        scene.wm = { _ in }
        #expect(try scene.state() == .problem(.statusStale))
        scene.agentFile = .fresh
        #expect(try scene.state() == .problem(.stuck))
    }

    @Test func aProblemBeatsStoppedAndDisconnected() throws {
        var scene = Scene()
        scene.wm = { $0["paired"] = false; Self.stopped(&$0) }
        scene.agent = { Self.setCore(&$0) { $0["reason"] = "refused" } }
        #expect(try scene.state() == .problem(.notPaired))
    }

    @Test func stoppedBeatsDisconnected() throws {
        var scene = Scene()
        scene.wm = Self.stopped
        scene.agentFile = .stopped
        scene.agent = {
            Self.setCore(&$0) { $0["reason"] = "refused"; $0["failing_since"] = "2026-11-22T04:00:00Z" }
        }
        #expect(try scene.state() == .stopped)
    }

    // MARK: a wm action on its way

    @Test func noProblemShowsWhileAnOwnerActionRuns() throws {
        var scene = Scene()
        scene.ctlRunning = .stop
        scene.agentFile = .missing
        scene.noAgent = true
        scene.wm = {
            Self.notRunning(&$0)
            $0["paired"] = false
        }
        #expect(try scene.state() == .idle)
    }

    // MARK: labels and glyphs, exactly

    @Test func labelsAndGlyphs() {
        let table: [(MenuState, String, String, Bool)] = [
            (.problem(.stuck), "Workflow Murygin: agent problem", "MenuBar/problem", true),
            (.stopped, "Workflow Murygin: agent stopped", "MenuBar/stopped", true),
            (.disconnected, "Workflow Murygin: not connected to the server", "MenuBar/disconnected", false),
            (.waiting(2), "Workflow Murygin: a session waits for you", "MenuBar/waiting", false),
            (.active(3), "Workflow Murygin: 3 sessions running", "MenuBar/active", false),
            (.active(1), "Workflow Murygin: 1 session running", "MenuBar/active", false),
            (.idle, "Workflow Murygin: agent running", "MenuBar/idle", false),
        ]
        for (state, label, image, disabled) in table {
            #expect(state.accessibilityLabel == label)
            #expect(state.imageName == image)
            #expect(state.appearsDisabled == disabled)
        }
    }
}
