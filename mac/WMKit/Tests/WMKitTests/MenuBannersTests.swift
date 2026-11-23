import Foundation
import Testing
import WMKit

struct MenuBannersTests {
    /// The contract's example files, with `change` applied to each document's JSON first.
    struct Scene {
        var state: MenuState = .waiting(1)
        var availability: WmAvailability = .ready
        var agent: (inout [String: Any]) -> Void = { _ in }
        var wm: (inout [String: Any]) -> Void = { _ in }
        var watchdog: (inout [String: Any]) -> Void = { _ in }
        var noAgent = false
        var noWm = false
        var noWatchdog = true
        /// The fixtures' agent and wm are 0.5.0.
        var app = SemVer(0, 5, 0)
        var setup: [SetupStepState] = SetupStep.allCases.map { SetupStepState(step: $0, status: .done) }
        var doctorErrors = 0
        var launcher: LauncherOffer = .notOffered
        var loginItemsBlocked = false
        /// The example watchdog file was written 4 s before this.
        var now = utc("2026-11-22T05:01:14Z")

        func banners() throws -> [MenuBanner] {
            MenuBanners.evaluate(
                state: state,
                wm: noWm ? nil : try ContractFiles.decode(WmStatus.self, "wm-status-v1.json", wm),
                agent: noAgent ? nil : try ContractFiles.decode(AgentStatus.self, "status-v1.json", agent),
                watchdog: noWatchdog
                    ? nil : try ContractFiles.decode(WatchdogStatus.self, "watchdog-v1.json", watchdog),
                availability: availability,
                version: app,
                setup: setup,
                doctorErrors: doctorErrors,
                launcher: launcher,
                loginItemsBlocked: loginItemsBlocked,
                now: now
            )
        }
    }

    private static func setJob(_ object: inout [String: Any], _ change: (inout [String: Any]) -> Void) {
        var jobs = object["jobs"] as! [String: Any]
        var agent = jobs["agent"] as! [String: Any]
        change(&agent)
        jobs["agent"] = agent
        object["jobs"] = jobs
    }

    private static func tripFuse(_ object: inout [String: Any]) {
        object["fuse"] = [
            "tripped": true, "since": "2026-11-22T04:00:00Z",
            "note": "3 crashes in 10 minutes\nlast: exit 1",
        ] as [String: Any]
    }

    private static func refuse(_ object: inout [String: Any]) {
        var core = object["core"] as! [String: Any]
        core["failing_since"] = "2026-11-22T05:00:00Z"
        core["reason"] = "refused"
        object["core"] = core
    }

    @Test func aHealthyMacHasNoBanner() throws {
        #expect(try Scene().banners().isEmpty)
    }

    @Test func setupNamesTheFirstMissingStepAndOpensGeneral() throws {
        var scene = Scene()
        scene.setup = [
            SetupStepState(step: .tools, status: .done),
            SetupStepState(step: .agentInstalled, status: .done),
            SetupStepState(step: .paired, status: .next),
            SetupStepState(step: .launchAgents, status: .missing),
            SetupStepState(step: .done, status: .missing),
        ]

        let banners = try scene.banners()

        #expect(banners == [MenuBanner(
            message: "Pair this Mac", button: "Set Up This Mac…",
            action: .settings(.general, nil)
        )])
    }

    @Test func aTrippedFuseOffersClearAndStartWithTheNotesFirstLine() throws {
        var scene = Scene()
        scene.state = .problem(.crashLoop)
        scene.wm = Self.tripFuse

        let banners = try scene.banners()

        #expect(banners == [MenuBanner(
            message: "The agent stopped itself after repeated crashes - 3 crashes in 10 minutes",
            button: "Clear and Start", action: .ctl(.start)
        )])
    }

    @Test func anAgentThatIsNotRunningOffersStartWhenTheJobIsNotLoaded() throws {
        var scene = Scene()
        scene.state = .problem(.agentNotRunning)
        scene.wm = {
            Self.setJob(&$0) {
                $0["loaded"] = false
                $0["running"] = false
                $0["pid"] = NSNull()
            }
        }

        let banners = try scene.banners()

        #expect(banners == [MenuBanner(
            message: "The agent is not running", button: "Start Agent", action: .ctl(.start)
        )])
    }

    @Test func anAgentThatIsNotRunningOffersRestartWhenTheJobIsLoaded() throws {
        var scene = Scene()
        scene.state = .problem(.agentNotRunning)
        scene.noAgent = true
        scene.wm = {
            Self.setJob(&$0) {
                $0["running"] = false
                $0["pid"] = NSNull()
            }
        }

        let banners = try scene.banners()

        #expect(banners == [MenuBanner(
            message: "The agent is not running", button: "Restart Agent", action: .ctl(.restart)
        )])
    }

    private static func unanswered(_ object: inout [String: Any]) {
        setJob(&object) {
            for key in ["loaded", "running", "pid", "enabled"] { $0[key] = NSNull() }
        }
    }

    @Test func anAgentNotRunningWhileLaunchdDidNotAnswerOffersTryAgainNotStart() throws {
        var scene = Scene()
        scene.state = .problem(.agentNotRunning)
        scene.wm = Self.unanswered

        let banners = try scene.banners()

        #expect(banners == [MenuBanner(
            message: "Agent state unknown - launchctl did not answer in time", button: "Try Again",
            action: .refresh
        )])
    }

    @Test func aTrippedFuseWhileLaunchdDidNotAnswerOffersTryAgainNotStart() throws {
        var scene = Scene()
        scene.state = .problem(.crashLoop)
        scene.wm = {
            Self.tripFuse(&$0)
            Self.unanswered(&$0)
        }

        let banners = try scene.banners()

        #expect(banners.map(\.button) == ["Try Again"])
        #expect(banners.map(\.action) == [.refresh])
    }

    @Test func withoutAWmAnswerTheNotRunningBannerOffersNoStart() throws {
        var scene = Scene()
        scene.state = .problem(.agentNotRunning)
        scene.noWm = true

        let banners = try scene.banners()

        #expect(banners.map(\.action) == [.refresh])
        #expect(banners.map(\.message) == ["Agent state unknown - tether has not answered yet"])
    }

    private static func probe(loaded: Bool?, enabled: Bool?) -> (inout [String: Any]) -> Void {
        { object in
            var agent = object["agent"] as! [String: Any]
            agent["loaded"] = loaded ?? NSNull()
            agent["enabled"] = enabled ?? NSNull()
            agent["running"] = false
            agent["pid"] = NSNull()
            object["agent"] = agent
        }
    }

    @Test func withLaunchdSilentForWmTheWatchdogsLoadedReadingOffersRestart() throws {
        var scene = Scene()
        scene.state = .problem(.agentNotRunning)
        scene.wm = Self.unanswered
        scene.noAgent = true
        scene.noWatchdog = false
        scene.watchdog = Self.probe(loaded: true, enabled: true)

        #expect(try scene.banners() == [MenuBanner(
            message: "The agent is not running", button: "Restart Agent", action: .ctl(.restart)
        )])
    }

    @Test func withLaunchdSilentForWmTheWatchdogsUnloadedReadingOffersStart() throws {
        var scene = Scene()
        scene.state = .problem(.agentNotRunning)
        scene.wm = Self.unanswered
        scene.noWatchdog = false
        scene.watchdog = Self.probe(loaded: false, enabled: true)

        #expect(try scene.banners().map(\.action) == [.ctl(.start)])
    }

    @Test func aStaleWatchdogReadingOffersOnlyTryAgain() throws {
        var scene = Scene()
        scene.state = .problem(.agentNotRunning)
        scene.wm = Self.unanswered
        scene.noWatchdog = false
        scene.watchdog = Self.probe(loaded: true, enabled: true)
        scene.now = utc("2026-11-22T05:02:11Z")

        #expect(try scene.banners().map(\.action) == [.refresh])
    }

    @Test func withNoReadingOfLaunchdAnywhereTheBannerOffersTryAgain() throws {
        var scene = Scene()
        scene.state = .problem(.agentNotRunning)
        scene.wm = Self.unanswered
        scene.noWatchdog = false
        scene.watchdog = Self.probe(loaded: nil, enabled: nil)

        #expect(try scene.banners().map(\.action) == [.refresh])
    }

    @Test func theBannersRestartSaysItAsksWhileSessionsAreLive() throws {
        var scene = Scene()
        scene.state = .problem(.agentNotRunning)
        scene.wm = { Self.setJob(&$0) { $0["running"] = false; $0["pid"] = NSNull() } }

        #expect(try scene.banners().map(\.button) == ["Restart Agent…"])
    }

    @Test func anAgentTheOwnerStoppedHasNoBanner() throws {
        var scene = Scene()
        scene.state = .stopped

        #expect(try scene.banners().isEmpty)
    }

    @Test func aRefusedTokenOffersPairAgain() throws {
        var scene = Scene()
        scene.state = .disconnected
        scene.agent = Self.refuse

        let banners = try scene.banners()

        #expect(banners == [MenuBanner(
            message: "The server refused this Mac's token", button: "Pair Again…",
            action: .settings(.connection, .pairAgain)
        )])
    }

    @Test func anOlderAgentOffersTheUpdateThatRunsAtOnce() throws {
        var scene = Scene()
        scene.app = SemVer(0, 6, 0)

        let banners = try scene.banners()

        #expect(banners == [MenuBanner(
            message: "Agent 0.5.0 is older than this app (0.6.0)", button: "Update Agent",
            action: .settings(.agent, .updateAgent)
        )])
    }

    @Test func aPreContractBannerHasNoButton() throws {
        var scene = Scene()
        scene.availability = .preContract
        scene.noWm = true
        scene.noAgent = true

        let banners = try scene.banners()

        #expect(banners == [MenuBanner(message: "This agent is older than the app and has no JSON commands - update it from the panel's Watchdog section")])
        #expect(banners.first?.button == nil)
        #expect(banners.first?.action == nil)
    }

    @Test func anOlderAppSaysHowToUpdate() throws {
        var scene = Scene()
        scene.app = SemVer(0, 4, 1)

        let banners = try scene.banners()

        #expect(banners == [MenuBanner(
            message: "This app (0.4.1) is older than the agent (0.5.0)", button: "How to Update",
            action: .settings(.general, nil)
        )])
    }

    @Test func aNewerContractSaysHowToUpdate() throws {
        var scene = Scene()
        scene.availability = .newerContract
        scene.noWm = true
        scene.noAgent = true

        let banners = try scene.banners()

        #expect(banners == [MenuBanner(
            message: "This agent is newer than the app - update the app", button: "How to Update",
            action: .settings(.general, nil)
        )])
    }

    @Test func doctorErrorsOpenDiagnostics() throws {
        var scene = Scene()
        scene.doctorErrors = 2

        #expect(try scene.banners() == [MenuBanner(
            message: "2 problems found", button: "Show Problems", action: .settings(.diagnostics, nil)
        )])
        scene.doctorErrors = 1
        #expect(try scene.banners().map(\.message) == ["1 problem found"])
    }

    @Test func bannersComeHighestFirst() throws {
        var scene = Scene()
        scene.state = .problem(.crashLoop)
        scene.app = SemVer(0, 4, 1)
        scene.doctorErrors = 3
        scene.wm = Self.tripFuse
        scene.agent = Self.refuse
        scene.setup = [
            SetupStepState(step: .tools, status: .next),
            SetupStepState(step: .done, status: .missing),
        ]

        let messages = try scene.banners().map(\.message)

        #expect(messages == [
            "Install the tools",
            "The agent stopped itself after repeated crashes - 3 crashes in 10 minutes",
            "The server refused this Mac's token",
            "This app (0.4.1) is older than the agent (0.5.0)",
            "3 problems found",
        ])
    }
    @Test func theLauncherBannersOpenTheAgentTabsSwitch() throws {
        var scene = Scene()
        scene.launcher = .switchToLauncher
        #expect(try scene.banners() == [MenuBanner(
            message: "Show the agent as Tether in Login Items", button: "Update Login Items…",
            action: .settings(.agent, .loginItems)
        )])

        let other = "/Applications/Tether.app/Contents/MacOS/agent-launcher"
        scene.launcher = .useThisCopy(other: other)
        #expect(try scene.banners() == [MenuBanner(
            message: "The agent starts through another copy of Tether: " + other, button: "Use This Copy…",
            action: .settings(.agent, .loginItems)
        )])
    }

    @Test func offersShownOnlyInTheAgentTabHaveNoBanner() throws {
        for offer in [LauncherOffer.notOffered, .active, .moveToApplications, .agentTooOld] {
            var scene = Scene()
            scene.launcher = offer
            #expect(try scene.banners().isEmpty)
        }
    }

    @Test func whileBlockedTheVersionBannerOffersNoUpdate() throws {
        var scene = Scene()
        scene.app = SemVer(0, 6, 0)
        let update = try scene.banners()
        #expect(update.map(\.button) == ["Update Agent"])

        scene.loginItemsBlocked = true
        let banners = try scene.banners()

        #expect(banners.count == 2)
        #expect(banners[0].action == .openLoginItems)
        #expect(banners[1] == MenuBanner(message: update[0].message))
    }

    @Test func theLauncherBannerRanksAfterTheAgentProblems() throws {
        var scene = Scene()
        scene.state = .problem(.crashLoop)
        scene.app = SemVer(0, 4, 1)
        scene.doctorErrors = 3
        scene.wm = Self.tripFuse
        scene.agent = Self.refuse
        scene.launcher = .switchToLauncher

        #expect(try scene.banners().map(\.message) == [
            "The agent stopped itself after repeated crashes - 3 crashes in 10 minutes",
            "The server refused this Mac's token",
            "This app (0.4.1) is older than the agent (0.5.0)",
            "3 problems found",
            "Show the agent as Tether in Login Items",
        ])
    }

    @Test func theLoginItemsBlockRanksFirstAmongTheAgentProblemsAndHidesTheLauncherOffer() throws {
        var scene = Scene()
        scene.state = .problem(.agentNotRunning)
        scene.wm = { object in
            Self.tripFuse(&object)
            Self.setJob(&object) { $0["loaded"] = false; $0["running"] = false; $0["pid"] = NSNull() }
        }
        scene.loginItemsBlocked = true
        scene.launcher = .switchToLauncher
        scene.setup = [
            SetupStepState(step: .tools, status: .next),
            SetupStepState(step: .done, status: .missing),
        ]

        let banners = try scene.banners()

        #expect(banners.map(\.message) == [
            "Install the tools",
            "macOS blocks Tether's background items: turn Tether on in System Settings > General > "
                + "Login Items & Extensions",
            "The agent stopped itself after repeated crashes - 3 crashes in 10 minutes",
            "The agent is not running",
        ])
        #expect(banners[1].button == "Open Login Items")
        #expect(banners[1].action == .openLoginItems)
    }
}
