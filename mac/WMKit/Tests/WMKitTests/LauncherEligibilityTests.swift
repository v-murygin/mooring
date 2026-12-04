import Foundation
import ServiceManagement
import Testing
import WMKit

private let home = URL(fileURLWithPath: "/Users/owner", isDirectory: true)
private let applications = "/Applications/Tether.app"
private let applicationsLauncher = applications + "/Contents/MacOS/agent-launcher"

/// `wm-status-v1.json` with `change` applied to both jobs.
private func status(
    _ name: String = "wm-status-v1.json", jobs change: (inout [String: Any]) -> Void = { _ in }
) throws -> WmStatus {
    var object = try ContractFiles.object(name)
    var jobs = object["jobs"] as! [String: [String: Any]]
    for key in ["agent", "watchdog"] {
        var job = jobs[key]!
        change(&job)
        jobs[key] = job
    }
    object["jobs"] = jobs
    return try ContractDecoder.make().decode(WmStatus.self, from: ContractFiles.json(object))
}

private func wmShape(_ job: inout [String: Any]) {
    job["program"] = "wm"
    job["launcher"] = NSNull()
    job["launcher_ok"] = NSNull()
}

private func offer(
    bundle: String, translocated: Bool = false, ownCheck: CodeCheckResult? = .pass, wm: WmStatus?
) -> LauncherOffer {
    LauncherEligibility.evaluate(
        bundleURL: URL(fileURLWithPath: bundle, isDirectory: true), home: home, translocated: translocated,
        ownCheck: ownCheck, jobs: wm?.jobs, capabilities: Capabilities.from(wm)
    )
}

struct LauncherEligibilityTests {
    struct Place: Sendable, CustomTestStringConvertible {
        let name: String
        let bundle: String
        var translocated = false
        var ownCheck: CodeCheckResult = .pass
        var agent05 = false
        let expected: LauncherOffer

        var testDescription: String { name }
    }

    static let places: [Place] = [
        Place(name: "/Applications", bundle: applications, expected: .switchToLauncher),
        Place(name: "~/Applications", bundle: "/Users/owner/Applications/Tether.app", expected: .switchToLauncher),
        Place(
            name: "translocated",
            bundle: "/private/var/folders/xy/abc/T/AppTranslocation/5D1E2F/d/Tether.app",
            translocated: true, expected: .moveToApplications
        ),
        Place(
            name: "translocated although the path reads /Applications", bundle: applications, translocated: true,
            expected: .moveToApplications
        ),
        Place(name: "a DMG volume", bundle: "/Volumes/Tether 0.6.0/Tether.app", expected: .moveToApplications),
        Place(
            name: "DerivedData",
            bundle: "/Users/owner/Library/Developer/Xcode/DerivedData/Tether-abc/Build/Products/Debug/Tether.app",
            ownCheck: .fail("code failed to satisfy specified code requirement(s)"), expected: .moveToApplications
        ),
        Place(name: "a folder inside Applications", bundle: "/Applications/Tools/Tether.app", expected: .moveToApplications),
        Place(
            name: "a failed own check", bundle: applications,
            ownCheck: .fail("code failed to satisfy specified code requirement(s)"), expected: .notOffered
        ),
        Place(name: "agent 0.5", bundle: applications, agent05: true, expected: .agentTooOld),
    ]

    @Test(arguments: places)
    func eachPlaceGetsItsOffer(_ place: Place) throws {
        let wm = place.agent05 ? try status("wm-status-0.5-v1.json") : try status(jobs: wmShape)
        #expect(offer(bundle: place.bundle, translocated: place.translocated, ownCheck: place.ownCheck, wm: wm)
            == place.expected)
    }

    @Test func eachOfferHasItsRow() {
        #expect(LoginItemsRow.make(.switchToLauncher) == LoginItemsRow(
            text: "Show the agent as Tether in Login Items", button: .updateLoginItems
        ))
        #expect(LoginItemsRow.make(.moveToApplications) == LoginItemsRow(
            text: "Move Tether to the Applications folder to show the agent as Tether in Login Items.", button: nil
        ))
        #expect(LoginItemsRow.make(.agentTooOld) == LoginItemsRow(
            text: "Update the agent to show it as Tether in Login Items", button: nil
        ))
        #expect(LoginItemsRow.make(.notOffered) == nil)
        #expect(LoginItemsButton.updateLoginItems.title == "Update Login Items…")
        #expect(LoginItemsButton.updateLoginItems.direction == .toLauncher)
    }

    @Test func anotherCopysLauncherOffersUseThisCopyWithItsPath() throws {
        let offered = offer(bundle: "/Users/owner/Applications/Tether.app", wm: try status())

        #expect(offered == .useThisCopy(other: applicationsLauncher))
        #expect(LoginItemsRow.make(offered) == LoginItemsRow(
            text: "The agent starts through another copy of Tether in /Applications", button: .useThisCopy
        ))
        #expect(LoginItemsButton.useThisCopy.title == "Use This Copy…")
        #expect(LoginItemsButton.useThisCopy.direction == .toLauncher)
    }

    @Test func theLauncherShapeOnOurCopyIsActive() throws {
        let offered = offer(bundle: applications, wm: try status())

        #expect(offered == .active)
        // The owner can always go back to tether, also before this copy's own check has answered.
        #expect(offer(bundle: applications, ownCheck: nil, wm: try status()) == .active)
        #expect(LoginItemsRow.make(offered) == LoginItemsRow(text: "Starts through Tether", button: .startWithoutTether))
        #expect(LoginItemsButton.startWithoutTether.title == "Start Without Tether…")
        #expect(LoginItemsButton.startWithoutTether.direction == .toWm)
    }

    @Test func nothingIsOfferedWithoutAReadingAPlistOrAnAnsweredCheck() throws {
        #expect(offer(bundle: applications, wm: nil) == .notOffered)
        #expect(offer(bundle: applications, ownCheck: nil, wm: try status(jobs: wmShape)) == .notOffered)
        let noPlist = try status { job in
            job["plist"] = false
            job["program"] = NSNull()
            job["launcher"] = NSNull()
        }
        #expect(offer(bundle: applications, wm: noPlist) == .notOffered)
    }

    @Test func aNewInstallUsesThisCopysLauncherOnlyWhenItIsEligible() throws {
        let wm = try status(jobs: wmShape)
        func choice(_ bundle: String, check: CodeCheckResult? = .pass, wm: WmStatus?) -> LauncherChoice {
            LauncherEligibility.choice(
                bundleURL: URL(fileURLWithPath: bundle, isDirectory: true), home: home, translocated: false,
                ownCheck: check, capabilities: Capabilities.from(wm)
            )
        }

        #expect(choice(applications, wm: wm) == .use(URL(fileURLWithPath: applicationsLauncher)))
        #expect(choice("/Users/owner/Applications/Tether.app", wm: wm)
            == .use(URL(fileURLWithPath: "/Users/owner/Applications/Tether.app/Contents/MacOS/agent-launcher")))
        #expect(choice("/Volumes/Tether/Tether.app", wm: wm) == .keep)
        #expect(choice(applications, check: .fail("not signed"), wm: wm) == .keep)
        #expect(choice(applications, check: nil, wm: wm) == .keep)
        #expect(choice(applications, wm: try status("wm-status-0.5-v1.json")) == .keep)
        #expect(LauncherEligibility.choice(
            bundleURL: URL(fileURLWithPath: applications, isDirectory: true), home: home, translocated: false,
            ownCheck: .pass, capabilities: Capabilities.from(wm), launcherOff: true
        ) == .keep)
    }
}

struct LauncherConfirmTests {
    private let own = URL(fileURLWithPath: applicationsLauncher)

    @Test func updateLoginItemsAsksWithItsTitleBodyAndButtons() {
        let command = LauncherConfirm.command(.toLauncher, ownLauncher: own, watchdog: true)
        let confirm = LauncherConfirm.make(.toLauncher, cli: "tether", command: command)

        #expect(command == .install(watchdog: true, launcher: .use(own)))
        #expect(confirm.title == "Update Login Items?")
        #expect(confirm.intro == "The agent and the watchdog restart once. Sessions keep running in tmux and the "
            + "panel reconnects in a few seconds. macOS then shows \"App Background Activity\" for Tether.")
        #expect(confirm.command == "tether install --watchdog --launcher " + applicationsLauncher)
        #expect(confirm.confirm == "Update")
        #expect(!confirm.defaultsToCancel)
    }

    @Test func startWithoutTetherAsksWithItsTitleBodyAndButtons() {
        let command = LauncherConfirm.command(.toWm, ownLauncher: own, watchdog: true)
        let confirm = LauncherConfirm.make(.toWm, cli: "tether", command: command)

        #expect(command == .install(watchdog: true, launcher: .noLauncher))
        #expect(confirm.title == "Start the Agent Without Tether?")
        #expect(confirm.intro == "The agent and the watchdog restart once. Sessions keep running in tmux and the "
            + "panel reconnects in a few seconds. macOS then lists them as tether.")
        #expect(confirm.command == "tether install --watchdog --no-launcher")
        #expect(confirm.confirm == "Start Without Tether")
        #expect(!confirm.defaultsToCancel)
    }

    @Test func withoutAWatchdogPlistTheSwitchLeavesTheWatchdogOut() {
        #expect(LauncherConfirm.command(.toLauncher, ownLauncher: own, watchdog: false)
            == .install(watchdog: false, launcher: .use(own)))
        #expect(LauncherConfirm.command(.toWm, ownLauncher: own, watchdog: false)
            == .install(watchdog: false, launcher: .noLauncher))
    }
}

struct LoginItemsStatusTests {
    private let folder = TempFolder()

    private func scenario(_ answer: String?) throws -> ScenarioLoginItemsStatus {
        let file = folder.file("loginitems-\(UUID().uuidString).txt")
        if let answer {
            try answer.write(to: file, atomically: true, encoding: .utf8)
        }
        return ScenarioLoginItemsStatus(answerFile: file)
    }

    @Test func requiresApprovalBlocksEnabledNotRegisteredNotFoundDoNot() throws {
        #expect(LoginItemsStatus.blocks(.requiresApproval))
        for status in [SMAppService.Status.enabled, .notRegistered, .notFound] {
            #expect(!LoginItemsStatus.blocks(status))
        }
        let plist = folder.file("agent.plist")
        #expect(try scenario("requiresApproval\n").agentBlocked(plist: plist))
        for word in ["enabled", "notRegistered", "notFound"] {
            #expect(try !scenario(word).agentBlocked(plist: plist))
        }
        // A scenario without the file runs as a Mac where Tether is on.
        #expect(try !scenario(nil).agentBlocked(plist: plist))
    }

    @Test func theAgentPlistIsTheOneInLaunchAgentsNamedByItsLabel() {
        #expect(LoginItemsStatus.agentPlist(home: home, label: "com.murygin.workflow-murygin.agent").path
            == "/Users/owner/Library/LaunchAgents/com.murygin.workflow-murygin.agent.plist")
        #expect(LoginItemsStatus.agentPlist(home: home, label: nil).path
            == "/Users/owner/Library/LaunchAgents/com.murygin.workflow-murygin.agent.plist")
        // A label is a name, never a path.
        #expect(LoginItemsStatus.agentPlist(home: home, label: "../x").path
            == "/Users/owner/Library/LaunchAgents/com.murygin.workflow-murygin.agent.plist")
    }

    @Test func whileBlockedTheReasonIsTheBlockWhateverElseRuns() {
        let help = "Turn Tether on in Login Items first."
        #expect(LoginItemsGate.reason(blocked: true, lockReason: nil) == help)
        #expect(LoginItemsGate.reason(blocked: true, lockReason: "An install of the agent is running") == help)
        #expect(LoginItemsGate.reason(blocked: false, lockReason: "An install of the agent is running")
            == "An install of the agent is running")
        #expect(LoginItemsGate.reason(blocked: false, lockReason: nil) == nil)
    }

    @Test func theBlockedLineAndOpenLoginItemsShowInTheAgentTabAndAsAMenuBanner() throws {
        let line = "macOS blocks Tether's background items: turn Tether on in System Settings > General > "
            + "Login Items & Extensions"
        #expect(LoginItemsRow.blocked == LoginItemsRow(text: line, button: nil))
        #expect(LoginItemsText.openLoginItems == "Open Login Items")

        let banners = MenuBanners.evaluate(
            state: .problem(.agentNotRunning), wm: try status(), agent: nil, watchdog: nil, availability: .ready,
            version: SemVer(0, 5, 0), setup: [], doctorErrors: 0, loginItemsBlocked: true,
            now: utc("2026-11-22T05:01:14Z")
        )
        #expect(banners.first == MenuBanner(
            message: "macOS blocks Tether's background items", button: "Open Login Items", action: .openLoginItems
        ))
    }

    @Test func thePrivacyRecommendationOpensFullDiskAccess() {
        #expect(LoginItemsText.privacy == "Prefer folders outside Desktop, Documents and Downloads. If the agent "
            + "needs one of them, allow that folder when macOS asks. Full Disk Access for Tether would also reach "
            + "every session the panel starts.")
        #expect(LoginItemsText.openPrivacySettings == "Open Privacy Settings")
        #expect(LoginItemsText.privacySettings.absoluteString
            == "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles")
        #expect(LoginItemsRow.make(.active)?.showsPrivacy == true)
        #expect(LoginItemsRow.make(.switchToLauncher)?.showsPrivacy == true)
        #expect(LoginItemsRow.make(.moveToApplications)?.showsPrivacy == false)
    }
}

@MainActor
struct LauncherStoreTests {
    private let state = TempFolder()

    private final class Reader: LoginItemsStatusReading, @unchecked Sendable {
        let lock = NSLock()
        var answer = false
        var plists: [URL] = []

        func agentBlocked(plist: URL) -> Bool {
            lock.withLock {
                plists.append(plist)
                return answer
            }
        }
    }

    private struct Checker: CodeChecking {
        let answer: CodeCheckResult
        func check(_ url: URL, requirement: String) -> CodeCheckResult {
            requirement == CodeRequirement.developerID(identifier: CodeRequirement.launcherIdentifier)
                && url.path == applicationsLauncher ? answer : .fail("checked another file")
        }
    }

    private func store(_ fake: FakeWm, reader: Reader, check: CodeCheckResult = .pass) -> (LauncherStore, StatusStore) {
        let client = WmClient(wm: fake.url, home: home, user: "owner", sshAuthSock: nil)
        let status = StatusStore(stateDir: state.url, client: client, isAlive: { _ in true })
        let store = LauncherStore(
            status: status, reader: reader, checker: Checker(answer: check),
            bundleURL: URL(fileURLWithPath: applications, isDirectory: true), home: home, translocated: false
        )
        return (store, status)
    }

    /// Jobs that start tether directly, with the owner's saved choice as given.
    private func wmShapeAgent(launcherOff: Bool?) throws -> FakeWm {
        var object = try ContractFiles.object("wm-status-v1.json")
        var jobs = object["jobs"] as! [String: [String: Any]]
        for key in ["agent", "watchdog"] {
            jobs[key]?["program"] = "wm"
            jobs[key]?["launcher"] = NSNull()
        }
        object["jobs"] = jobs
        object["launcher_off"] = launcherOff ?? NSNull()
        if launcherOff == nil { object.removeValue(forKey: "launcher_off") }
        return try FakeWm(answering: String(decoding: try ContractFiles.json(object), as: UTF8.self))
    }

    @Test func aStatusWithLauncherOffGetsNoBannerAndPairOrJoinInstallsKeepTheChoice() async throws {
        let fake = try wmShapeAgent(launcherOff: true)
        let (store, status) = store(fake, reader: Reader())
        await status.refresh()
        await store.checkOwnLauncher()

        #expect(store.launcherOff)
        // The Agent tab keeps the way back; the menu stops asking.
        #expect(store.offer == .switchToLauncher)
        #expect(store.bannerOffer == .notOffered)
        // A launcher flag would clear the owner's choice: a new install names none.
        #expect(store.choice == .keep)
        #expect(AgentActions.repair(status.wm) == .install(watchdog: true, launcher: .keep))
    }

    @Test func withoutASavedChoiceTheMenuOffersTheLauncher() async throws {
        for launcherOff in [false, nil] as [Bool?] {
            let fake = try wmShapeAgent(launcherOff: launcherOff)
            let (store, status) = store(fake, reader: Reader())
            await status.refresh()
            await store.checkOwnLauncher()

            #expect(!store.launcherOff)
            #expect(store.bannerOffer == .switchToLauncher)
            #expect(store.choice == .use(URL(fileURLWithPath: applicationsLauncher)))
        }
    }

    @Test func whileBlockedEveryStartUpdateAndInstallIsRefusedInOnePlaceAndRestartStillRuns() async throws {
        let fake = try FakeWm("""
            case "$1" in
              status) cat "$DIR/status.json" ;;
              ctl) cat "$DIR/ctl.json" ;;
              install) echo installed ;;
            esac
            """)
        try fake.answer(try ContractFiles.text("wm-status-v1.json"), as: "status.json")
        try fake.answer(try ContractFiles.text("wm-ctl-v1.json"), as: "ctl.json")
        let reader = Reader()
        reader.answer = true
        let (store, status) = store(fake, reader: reader)
        let runner = ActionRunner(status: status)
        #expect(store.blocked)
        let help = "Turn Tether on in Login Items first."

        // The Doctor's Start and Clear and Start, the menu's and the Agent tab's all reach this call.
        let start = await status.ctl(.start)
        #expect(start == .refused(help))
        #expect(start.reply(CtlAnswer.self).message == help)
        let update = await runner.run(.ctl(.update(tag: "v0.6.0")), key: .agent(.updateAgent), title: "Update")
        #expect(update == RunResult(ok: false, exit: nil, message: help, refused: true))
        let repair = await runner.run(.install(watchdog: true), key: .agent(.repair), title: "Repair")
        #expect(repair.refused)
        #expect(runner.progress(for: .agent(.repair))?.resultLine == help)
        #expect(!fake.calls().contains { $0.hasPrefix("ctl|start") || $0.hasPrefix("ctl|update") || $0.hasPrefix("install|") })

        let restart = await status.ctl(.restart)
        #expect(restart.reply(CtlAnswer.self).message == nil)
        #expect(fake.calls().contains("ctl|restart|--json|"))

        reader.lock.withLock { reader.answer = false }
        store.refresh()
        _ = await status.ctl(.start)
        #expect(fake.calls().contains("ctl|start|--json|"))
    }

    @Test func whileBlockedEveryActionThatLoadsTheJobsWaitsAndStopAndRestartDoNot() async throws {
        let fake = try FakeWm(answering: ContractFiles.text("wm-status-v1.json"))
        let reader = Reader()
        reader.answer = true
        let (store, _) = store(fake, reader: reader)
        #expect(store.blocked)

        #expect(store.bootstrapReason(lockReason: nil) == "Turn Tether on in Login Items first.")
        #expect(store.bootstrapReason(lockReason: "An install of the agent is running")
            == "Turn Tether on in Login Items first.")
        let own = URL(fileURLWithPath: applicationsLauncher)
        for command in [
            WmCommand.ctl(.start), .ctl(.update(tag: "v0.6.0")), .install(watchdog: true),
            .install(watchdog: false, launcher: .use(own)), .install(watchdog: true, launcher: .noLauncher),
        ] {
            #expect(LoginItemsGate.loads(command), "\(command)")
        }
        for command in [WmCommand.ctl(.stop), .ctl(.restart), .status, .doctor, .tools] {
            #expect(!LoginItemsGate.loads(command), "\(command)")
        }
    }

    @Test func eachStatusRefreshReadsTheLoginItemsSwitchAgain() async throws {
        let fake = try FakeWm(answering: ContractFiles.text("wm-status-v1.json"))
        let reader = Reader()
        let (store, status) = store(fake, reader: reader)
        #expect(!store.blocked)

        reader.lock.withLock { reader.answer = true }
        await status.refresh()
        #expect(store.blocked)
        #expect(reader.lock.withLock { reader.plists.last?.path }
            == "/Users/owner/Library/LaunchAgents/com.murygin.workflow-murygin.agent.plist")

        reader.lock.withLock { reader.answer = false }
        await status.refreshAfterAction()
        #expect(!store.blocked)
    }

    @Test func theOwnCheckRunsOnceAndDecidesTheOffer() async throws {
        var object = try ContractFiles.object("wm-status-v1.json")
        var jobs = object["jobs"] as! [String: [String: Any]]
        jobs["agent"]?["program"] = "wm"
        object["jobs"] = jobs
        let fake = try FakeWm(answering: String(decoding: try ContractFiles.json(object), as: UTF8.self))
        let (store, status) = store(fake, reader: Reader())
        await status.refresh()
        #expect(store.ownCheck == nil)
        #expect(store.offer == .notOffered)

        await store.checkOwnLauncher()

        #expect(store.ownCheck == .pass)
        #expect(store.offer == .switchToLauncher)
        #expect(store.choice == .use(URL(fileURLWithPath: applicationsLauncher)))
    }
}
