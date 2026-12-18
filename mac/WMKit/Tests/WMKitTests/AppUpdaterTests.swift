import Foundation
import Testing
import UserNotifications
@testable import WMKit

@MainActor
@Suite(.timeLimit(.minutes(1)))
struct AppUpdaterTests {
    /// What a test changes while the updater runs.
    @MainActor
    private final class Knobs {
        var ghFound = true
        var blocker: String?
        var sleeps: [Duration] = []
        var sleepsAllowed = Int.max
        var idle = true
    }

    /// One updater over a world, with everything it would ask the system answered by fakes.
    @MainActor
    private final class Rig {
        let world: UpdateWorld
        let checker: FakeCodeChecker
        let events = UpdateEvents()
        let defaults = ThrowawayDefaults()
        let preferences: Preferences
        let knobs = Knobs()
        let updater: AppUpdater

        var ghFound: Bool { get { knobs.ghFound } set { knobs.ghFound = newValue } }
        var blocker: String? { get { knobs.blocker } set { knobs.blocker = newValue } }
        let mountList = MountList()
        var mounts: [String] { get { mountList.paths } set { mountList.paths = newValue } }
        var sleeps: [Duration] { knobs.sleeps }
        var sleepsAllowed: Int { get { knobs.sleepsAllowed } set { knobs.sleepsAllowed = newValue } }

        init(
            world: UpdateWorld, app: SemVer = SemVer(0, 5, 0), checker: FakeCodeChecker = FakeCodeChecker(),
            quitCheckLimit: Duration = .seconds(15)
        ) {
            self.world = world
            self.checker = checker
            preferences = Preferences(defaults: defaults.defaults)
            let knobs = knobs
            let events = events
            let mountList = mountList
            updater = AppUpdater(
                setup: AppUpdater.Setup(
                    app: app, bundleID: UpdateWorld.bundleID, bundle: world.bundle, cache: world.cache,
                    tools: world.tools,
                    runner: ProcessToolRunner(environment: UpdateTools.environment(home: world.root.url)),
                    checker: checker, finisher: RecordingFinisher(events: events),
                    notice: RecordingNotice(events: events), pid: 4242,
                    mounts: { mountList.paths }
                ),
                preferences: preferences,
                locateGh: { knobs.ghFound ? world.gh : nil },
                blocker: { knobs.blocker },
                terminate: { events.lines.append("terminate") },
                quitCheckLimit: quitCheckLimit,
                idle: { knobs.idle },
                sleep: { duration in
                    try await MainActor.run {
                        knobs.sleeps.append(duration)
                        if knobs.sleeps.count > knobs.sleepsAllowed { throw CancellationError() }
                    }
                }
            )
        }

        func ready(_ version: String = "0.6.1") async throws {
            try world.publish(version)
            await updater.check(manual: true)
            await updater.download()
        }
    }

    private func waitUntil(_ condition: @MainActor () -> Bool) async throws {
        for _ in 0..<500 where !condition() {
            try await Task.sleep(for: .milliseconds(20))
        }
        #expect(condition())
    }

    private static func release(_ version: String) -> AppRelease {
        let dmg = "Mooring-\(version).dmg"
        return AppRelease(version: SemVer(version)!, dmg: dmg, sha: dmg + ".sha256", size: 4000)
    }

    // MARK: The whole chain

    @Test func theArgvOfEveryStepAndTheEnvHasNoGhToken() async throws {
        let rig = try Rig(world: UpdateWorld())
        try await rig.ready()
        #expect(rig.updater.state == .ready(Self.release("0.6.1")))

        let calls = rig.world.calls()
        try #require(calls.count == 8)
        #expect(calls[0] == "gh|release|view|-R|v-murygin/mooring|--json|tagName,isDraft,isPrerelease,assets|")
        let downloadPrefix = "gh|release|download|v0.6.1|-R|v-murygin/mooring|-p|Mooring-0.6.1.dmg"
            + "|-p|Mooring-0.6.1.dmg.sha256|-D|"
        #expect(calls[1].hasPrefix(downloadPrefix) && calls[1].hasSuffix("|"))
        let folder = String(calls[1].dropFirst(downloadPrefix.count).dropLast())
        #expect(folder.wholeMatch(of: /.+\/cache\/update-0\.6\.1-[0-9A-F-]{36}/) != nil)
        #expect(folder.hasPrefix(rig.world.cache.path))
        let dmg = folder + "/Mooring-0.6.1.dmg"
        let mount = folder + "/" + UpdateWorld.mountName
        #expect(calls[2] == "spctl|-a|-vv|-t|open|--context|context:primary-signature|\(dmg)|")
        #expect(calls[3] == "hdiutil|attach|-nobrowse|-readonly|-noautoopen|-mountrandom|\(folder)|-plist|\(dmg)|")
        #expect(calls[4] == "spctl|-a|-vv|-t|exec|\(mount)/Mooring.app|")
        let ditto = try #require(calls[5].wholeMatch(of: /ditto\|(.+)\|(.+)\|/))
        #expect(String(ditto.output.1) == mount + "/Mooring.app")
        let staged = String(ditto.output.2)
        #expect(calls[6] == "hdiutil|detach|\(mount)|")
        #expect(calls[7] == "spctl|-a|-vv|-t|exec|\(staged)|")

        let env = try #require(rig.world.text("env-gh.log")).split(separator: "\n").compactMap { line in
            line.split(separator: "=", maxSplits: 1).first.map(String.init)
        }
        // What sh itself adds is not the app's.
        let keys = Set(env).subtracting(["PWD", "SHLVL", "_", "OLDPWD"])
        #expect(keys == ["HOME", "PATH", "LANG", "GH_PROMPT_DISABLED", "GH_NO_UPDATE_NOTIFIER", "NO_COLOR"])
        #expect(!keys.contains { $0.contains("TOKEN") })
        let text = rig.world.text("env-gh.log") ?? ""
        #expect(text.contains("GH_PROMPT_DISABLED=1\n"))
        #expect(text.contains("GH_NO_UPDATE_NOTIFIER=1\n"))
        #expect(text.contains("NO_COLOR=1\n"))
        #expect(text.contains("PATH=\(WmLocator.launchdPath(home: rig.world.root.url))\n"))

        // Checked against Mooring's Developer ID twice: on the image and once staged.
        let requirement = CodeRequirement.developerID(identifier: UpdateWorld.bundleID)
        #expect(rig.checker.checked.map(\.url.path) == [mount + "/Mooring.app", staged])
        #expect(rig.checker.checked.allSatisfy { $0.requirement == requirement })
        // The cache is gone once the copy is staged; the running app is untouched until the swap.
        #expect(rig.world.downloads().isEmpty)
        #expect(rig.world.staged().map(\.path) == [staged])
        #expect(UpdateWorld.digest(of: URL(fileURLWithPath: staged)) == UpdateWorld.digest(of: rig.world.image.appending(path: "Mooring.app")))
    }

    @Test func theStagedCopyIsNamedMooringUpdateUuidWithoutApp() async throws {
        let rig = try Rig(world: UpdateWorld())
        try await rig.ready()
        let name = try #require(rig.world.staged().first?.lastPathComponent)
        #expect(name.wholeMatch(of: /\.Mooring-update-[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}/) != nil)
        #expect(!name.hasSuffix(".app"))
        let mode = try FileManager.default.attributesOfItem(atPath: rig.world.staged()[0].path)[.posixPermissions] as? Int
        #expect(mode == 0o700)
    }

    @Test func progressIsBytesOnDiskOverTheAssetSize() async throws {
        let rig = try Rig(world: UpdateWorld())
        try rig.world.publish("0.6.1")
        try rig.world.answer("download.wait", "")
        await rig.updater.check(manual: true)
        let download = Task { await rig.updater.download() }
        try await waitUntil { rig.updater.state == .downloading(Self.release("0.6.1"), bytes: 1000) }
        #expect(rig.updater.state.fraction == 0.25)
        try Data().write(to: rig.world.root.file("go"))
        await download.value
        #expect(rig.updater.state == .ready(Self.release("0.6.1")))
    }

    @Test func theDownloadLineCountsMegabytes() {
        let big = AppRelease(version: SemVer(0, 6, 1), dmg: "Mooring-0.6.1.dmg", sha: "x", size: 18_000_000)
        #expect(AppUpdateState.downloading(big, bytes: 12_000_000).line(app: SemVer(0, 6, 0))
            == "Downloading 0.6.1 - 12 of 18 MB")
        let small = AppRelease(version: SemVer(0, 6, 1), dmg: "Mooring-0.6.1.dmg", sha: "x", size: 3_447_163)
        #expect(AppUpdateState.downloading(small, bytes: 1_200_000).line(app: SemVer(0, 6, 0))
            == "Downloading 0.6.1 - 1.2 of 3.4 MB")
    }

    @Test func stopEndsTheDownloadAndOffersTheUpdateAgain() async throws {
        let rig = try Rig(world: UpdateWorld())
        try rig.world.publish("0.6.1")
        try rig.world.answer("download.wait", "")
        await rig.updater.check(manual: true)
        let download = Task { await rig.updater.download() }
        try await waitUntil { if case .downloading = rig.updater.state { true } else { false } }
        rig.updater.stop()
        await download.value
        #expect(rig.updater.state == .available(Self.release("0.6.1")))
        #expect(rig.world.downloads().isEmpty)
        #expect(rig.world.staged().isEmpty)
    }

    // MARK: Failures

    enum Step: String, CaseIterable, Sendable {
        case download, checksumMismatch, sumNamesAnotherFile, spctlImage, attach, twoApps, checkOnImage
        case spctlApp, version, bundleID, ditto, checkStaged, spctlStaged
    }

    private static func breaking(_ step: Step, _ rig: Rig) throws {
        let world = rig.world
        switch step {
        case .download:
            try world.answer("download.exit", "1")
            try world.answer("download.err", "error connecting to api.github.com\n")
        case .checksumMismatch:
            try world.publish("0.6.1", sum: String(repeating: "0", count: 64))
        case .sumNamesAnotherFile:
            try world.publish("0.6.1")
            let file = world.releaseFolder.appending(path: "Mooring-0.6.1.dmg.sha256")
            let text = try String(contentsOf: file, encoding: .utf8).replacingOccurrences(of: "0.6.1", with: "0.6.0")
            try Data(text.utf8).write(to: file)
        case .spctlImage:
            try world.answer("spctl-open.err", "x.dmg: rejected\nsource=Unnotarized Developer ID\n")
        case .attach:
            try world.answer("attach.exit", "1")
        case .twoApps:
            try UpdateWorld.makeApp(
                at: world.image.appending(path: "Other.app"), version: "0.6.1", id: "x", payload: "x"
            )
        case .checkOnImage:
            rig.checker.set { _ in .fail("code failed to satisfy specified code requirement(s)") }
        case .spctlApp:
            try world.answer("spctl-exec.err", "Mooring.app: a sealed resource is missing or invalid\n")
            try world.answer("spctl-exec.exit", "1")
        case .version:
            try world.publish("0.6.1", appVersion: "0.6.0")
        case .bundleID:
            try world.publish("0.6.1", id: "com.example.other")
        case .ditto:
            try world.answer("ditto.exit", "1")
        case .checkStaged:
            rig.checker.set { url in
                url.lastPathComponent.hasPrefix(".Mooring-update-") ? .fail("a sealed resource is missing or invalid") : .pass
            }
        case .spctlStaged:
            try world.answer("spctl-exec-staged", "")
        }
    }

    private static func text(for step: Step) -> String {
        switch step {
        case .download: "Cannot reach GitHub: error connecting to api.github.com"
        case .checksumMismatch, .sumNamesAnotherFile: UpdateFailureText.damaged
        case .spctlImage, .checkOnImage, .spctlApp, .version, .bundleID, .checkStaged, .spctlStaged:
            UpdateFailureText.notTrusted
        case .attach: UpdateFailureText.cannotOpen
        case .twoApps: UpdateFailureText.notOneApp
        case .ditto: ""
        }
    }

    @Test(arguments: Step.allCases)
    func failureAtEachStepLeavesTheOriginalByteIdenticalAndRemovesTheCache(step: Step) async throws {
        let rig = try Rig(world: UpdateWorld())
        try rig.world.publish("0.6.1")
        try Self.breaking(step, rig)
        let before = rig.world.bundleDigest()

        await rig.updater.check(manual: true)
        await rig.updater.download()

        guard case .failed(let failure) = rig.updater.state else {
            Issue.record("\(step): \(rig.updater.state)")
            return
        }
        let expected = Self.text(for: step)
        if step == .ditto {
            #expect(failure.message.hasPrefix("Cannot replace Mooring in \(rig.world.apps.path): ditto: "))
            #expect(failure.message.hasSuffix(": Permission denied. Update by hand:"))
            #expect(failure.byHand)
        } else {
            #expect(failure.message == expected, "\(step)")
            #expect(!failure.byHand)
        }
        #expect(failure.release == Self.release("0.6.1"))
        #expect(rig.world.bundleDigest() == before)
        #expect(rig.world.downloads().isEmpty, "\(step)")
        #expect(rig.world.staged().isEmpty, "\(step)")
        #expect(rig.events.lines.isEmpty)
        // No mount is left behind once attach worked.
        if rig.world.calls().contains(where: { $0.hasPrefix("hdiutil|attach|") }) && step != .attach {
            #expect(rig.world.calls().contains { $0.hasPrefix("hdiutil|detach|") })
        }
    }

    @Test func checksumMismatch() async throws {
        let rig = try Rig(world: UpdateWorld())
        try rig.world.publish("0.6.1", sum: String(repeating: "a", count: 64))
        await rig.updater.check(manual: true)
        await rig.updater.download()
        #expect(rig.updater.state.line(app: SemVer(0, 5, 0))
            == "The download is damaged (checksum mismatch). Nothing was changed.")
        // Nothing past the checksum ran.
        #expect(!rig.world.calls().contains { $0.hasPrefix("spctl|") })
    }

    @Test func spctlRefusal() async throws {
        let rig = try Rig(world: UpdateWorld())
        try rig.world.publish("0.6.1")
        try rig.world.answer("spctl-open.err", "x.dmg: rejected\nsource=Unnotarized Developer ID\n")
        await rig.updater.check(manual: true)
        await rig.updater.download()
        #expect(rig.updater.state.line(app: SemVer(0, 5, 0))
            == "The download is not notarized or not signed by Mooring's developer. Nothing was changed.")
        #expect(!rig.world.calls().contains { $0.hasPrefix("hdiutil|") })
    }

    @Test func twoAppsOnTheImageIsRefused() async throws {
        let rig = try Rig(world: UpdateWorld())
        try rig.world.publish("0.6.1")
        try Self.breaking(.twoApps, rig)
        await rig.updater.check(manual: true)
        await rig.updater.download()
        #expect(rig.updater.state.line(app: SemVer(0, 5, 0)) == UpdateFailureText.notOneApp)
        #expect(rig.checker.checked.isEmpty)
        #expect(!rig.world.calls().contains { $0.hasPrefix("ditto|") })
    }

    @Test(arguments: [Step.version, .bundleID])
    func versionOrBundleIDMismatch(step: Step) async throws {
        let rig = try Rig(world: UpdateWorld())
        try rig.world.publish("0.6.1")
        try Self.breaking(step, rig)
        await rig.updater.check(manual: true)
        await rig.updater.download()
        #expect(rig.updater.state.line(app: SemVer(0, 5, 0)) == UpdateFailureText.notTrusted)
        #expect(!rig.world.calls().contains { $0.hasPrefix("ditto|") })
    }

    @Test func theStagedCopyIsCheckedAgain() async throws {
        let rig = try Rig(world: UpdateWorld())
        try rig.world.publish("0.6.1")
        try Self.breaking(.checkStaged, rig)
        await rig.updater.check(manual: true)
        await rig.updater.download()
        #expect(rig.updater.state.line(app: SemVer(0, 5, 0)) == UpdateFailureText.notTrusted)
        #expect(rig.checker.checked.count == 2)
        #expect(rig.world.calls().contains { $0.hasPrefix("ditto|") })
        #expect(rig.world.staged().isEmpty)
    }

    @Test func spctlNeedsExitZeroAcceptedAndNotarizedDeveloperIDAndHdiutilWarningsAreIgnored() {
        func result(_ exit: Int32, _ stderr: String) -> ToolResult {
            ToolResult(exit: exit, stdout: Data(), stderr: stderr)
        }
        let good = "/x/Mooring.dmg: accepted\nsource=Notarized Developer ID\norigin=Developer ID Application: A (S5W3985ZD8)\n"
        #expect(UpdateTools.spctlAccepts(result(0, good)))
        #expect(!UpdateTools.spctlAccepts(result(3, good)))
        #expect(!UpdateTools.spctlAccepts(result(0, "/x: accepted\nsource=Unnotarized Developer ID\n")))
        #expect(!UpdateTools.spctlAccepts(result(0, "/x: accepted\nsource=Apple System\n")))
        #expect(!UpdateTools.spctlAccepts(result(0, "/x: rejected\nsource=Notarized Developer ID\n")))
        #expect(!UpdateTools.spctlAccepts(result(0, "/x: accepted (not really)\nsource=Notarized Developer ID\n")))
        #expect(!UpdateTools.spctlAccepts(result(0, "")))
        // A warning on stderr does not stop the chain: the whole run above printed one at each attach
        // and detach, and the mount point comes from stdout alone.
        let plist = Data("""
            <?xml version="1.0" encoding="UTF-8"?>
            <plist version="1.0"><dict><key>system-entities</key><array>
            <dict><key>dev-entry</key><string>/dev/disk4</string></dict>
            <dict><key>mount-point</key><string>/c/update-1/dmg.BQyeEL</string></dict>
            </array></dict></plist>
            """.utf8)
        #expect(UpdateTools.mountPoint(attachPlist: plist) == "/c/update-1/dmg.BQyeEL")
        #expect(UpdateTools.mountPoint(attachPlist: Data("hdiutil: WARNING".utf8)) == nil)
    }

    // MARK: Checks

    @Test func upToDateAndNewer() async throws {
        let rig = try Rig(world: UpdateWorld(app: "0.6.1"), app: SemVer(0, 6, 1))
        try rig.world.publish("0.6.1")
        await rig.updater.check(manual: true)
        guard case .upToDate(let at) = rig.updater.state else {
            Issue.record("\(rig.updater.state)")
            return
        }
        #expect(rig.preferences.appUpdateCheckedAt == at)
        #expect(rig.updater.state.line(app: SemVer(0, 6, 1)) == "Mooring is up to date (checked \(Ages.clock(at)))")
        try rig.world.publish("0.6.2")
        await rig.updater.check(manual: true)
        #expect(rig.updater.state == .available(Self.release("0.6.2")))
        #expect(rig.updater.state.line(app: SemVer(0, 6, 1)) == "Mooring 0.6.2 is available")
        #expect(rig.updater.state.button == .update(SemVer(0, 6, 2)))
        #expect(rig.updater.availableVersion == SemVer(0, 6, 2))
    }

    @Test func missingAssetsSaysTheReleaseHasNoDownload() async throws {
        let rig = try Rig(world: UpdateWorld())
        try rig.world.answer("view.json", #"{"assets":[],"isDraft":false,"isPrerelease":false,"tagName":"v0.6.1"}"#)
        await rig.updater.check(manual: true)
        #expect(rig.updater.state.line(app: SemVer(0, 5, 0)) == "Release v0.6.1 has no Mooring download.")
    }

    @Test func ghMissingSignedOutNotFoundAndNetworkTexts() async throws {
        #expect(UpdateFailureText.gh(exit: 4, stderr: "") == .signedOut)
        #expect(UpdateFailureText.gh(exit: 1, stderr: "To get started with GitHub CLI, please run:  gh auth login\n")
            == .signedOut)
        #expect(UpdateFailureText.gh(exit: 1, stderr: "release not found\n") == .notVisible)
        #expect(UpdateFailureText.gh(exit: 1, stderr: "warning\nerror connecting to api.github.com\n")
            == .network("Cannot reach GitHub: error connecting to api.github.com"))
        let long = String(repeating: "x", count: 300)
        #expect(UpdateFailureText.gh(exit: 1, stderr: long) == .network("Cannot reach GitHub: " + String(repeating: "x", count: 200)))
        #expect(UpdateFailureText.signedOut == "Sign in to GitHub CLI first: run gh auth login in Terminal.")
        #expect(UpdateFailureText.ghMissing == "Install GitHub CLI in Tools to update Mooring from here.")

        let rig = try Rig(world: UpdateWorld())
        rig.ghFound = false
        await rig.updater.check(manual: true)
        #expect(rig.updater.state == .needsGh(UpdateFailureText.ghMissing))
        #expect(rig.updater.state.button == .openTools)

        rig.ghFound = true
        try rig.world.answer("view.exit", "4")
        await rig.updater.check(manual: true)
        #expect(rig.updater.state == .needsGh(UpdateFailureText.signedOut))
        #expect(rig.updater.state.button == .tryAgain)
    }

    @Test func releaseNotFoundMapsToTheCannotSeeText() async throws {
        let rig = try Rig(world: UpdateWorld())
        try rig.world.answer("view.err", "release not found\n")
        try rig.world.answer("view.exit", "1")
        await rig.updater.check(manual: true)
        #expect(rig.updater.state.line(app: SemVer(0, 5, 0))
            == "This GitHub account cannot see a Mooring release in v-murygin/mooring.")
        #expect(rig.updater.state.button == .tryAgain)
    }

    @Test func anAutomaticCheckThatFailsOnTheNetworkStaysSilentAManualOneShowsIt() async throws {
        let rig = try Rig(world: UpdateWorld())
        try rig.world.answer("view.err", "error connecting to api.github.com\n")
        try rig.world.answer("view.exit", "1")
        await rig.updater.check(manual: false)
        #expect(rig.updater.state == .idle)
        await rig.updater.check(manual: true)
        #expect(rig.updater.state.line(app: SemVer(0, 5, 0)) == "Cannot reach GitHub: error connecting to api.github.com")
    }

    @Test func blockedWhileAnotherActionRuns() async throws {
        let rig = try Rig(world: UpdateWorld())
        try rig.world.publish("0.6.1")
        rig.blocker = "The agent update is running"
        #expect(rig.updater.blockedReason == "Another action is running")
        await rig.updater.check(manual: false)
        #expect(rig.updater.state == .idle)
        await rig.updater.check(manual: true)
        #expect(rig.updater.state.line(app: SemVer(0, 5, 0)) == "Another action is running")
        #expect(rig.world.calls().isEmpty)

        rig.blocker = nil
        await rig.updater.check(manual: true)
        rig.blocker = "An install of the agent is running"
        await rig.updater.download()
        #expect(rig.updater.state.line(app: SemVer(0, 5, 0)) == "Another action is running")
        #expect(rig.world.calls().count == 1)
    }

    @Test func theDailyScheduleIsAMinuteAfterLaunchThen24Hours() async throws {
        let rig = try Rig(world: UpdateWorld(app: "0.6.1"), app: SemVer(0, 6, 1))
        try rig.world.publish("0.6.1")
        rig.sleepsAllowed = 3
        await rig.updater.runSchedule()
        #expect(rig.sleeps == [.seconds(60), .seconds(86_400), .seconds(86_400), .seconds(86_400)])
        #expect(rig.world.calls().filter { $0.hasPrefix("gh|release|view|") }.count == 3)
    }

    // MARK: Staged copies

    @Test func aNewerReleaseReplacesAnEarlierStagedCopy() async throws {
        let rig = try Rig(world: UpdateWorld())
        try await rig.ready("0.6.1")
        let first = try #require(rig.world.staged().first)

        // Later, then an automatic check finds a newer release.
        try rig.world.publish("0.6.2")
        await rig.updater.check(manual: false)
        #expect(rig.updater.state == .available(Self.release("0.6.2")))
        #expect(rig.world.staged().isEmpty)
        await rig.updater.download()
        #expect(rig.world.text("staged-at-download.txt")?.trimmingCharacters(in: .whitespacesAndNewlines) == "0")
        #expect(rig.updater.state == .ready(Self.release("0.6.2")))
        let staged = rig.world.staged()
        #expect(staged.count == 1)
        #expect(staged.first != first)

        rig.updater.relaunch()
        try await waitUntil { rig.events.lines.last == "terminate" }
        let info = try #require(NSDictionary(contentsOf: rig.world.bundle.appending(path: "Contents/Info.plist")))
        #expect(info["CFBundleShortVersionString"] as? String == "0.6.2")
    }

    @Test func theSameReleaseFoundAgainKeepsTheStagedCopy() async throws {
        let rig = try Rig(world: UpdateWorld())
        try await rig.ready("0.6.1")
        let staged = rig.world.staged()
        await rig.updater.check(manual: false)
        #expect(rig.updater.state == .ready(Self.release("0.6.1")))
        #expect(rig.world.staged() == staged)
    }

    @Test func aLeftoverStagedCopyFromACrashedRunIsRemovedAtLaunch() async throws {
        let world = try UpdateWorld()
        let leftover = world.apps.appending(path: ".Mooring-update-\(UUID().uuidString)")
        try UpdateWorld.makeApp(at: leftover, version: "0.6.1", id: UpdateWorld.bundleID, payload: "half")
        let rig = Rig(world: world)
        await rig.updater.launch()
        #expect(world.staged().isEmpty)
        #expect(FileManager.default.fileExists(atPath: world.bundle.path))
    }

    @Test func theLaunchSweepDetachesMountsUnderTheCacheRemovesUpdateDirsAndOnlyMooringUpdateUuidEntries() async throws {
        let world = try UpdateWorld()
        let manager = FileManager.default
        let download = world.cache.appending(path: "update-0.6.1-\(UUID().uuidString)")
        let mount = download.appending(path: "dmg.q7I6Jl")
        try manager.createDirectory(at: mount, withIntermediateDirectories: true)
        let otherCache = world.cache.appending(path: "logs")
        try manager.createDirectory(at: otherCache, withIntermediateDirectories: true)
        let uuidCopy = world.apps.appending(path: ".Mooring-update-\(UUID().uuidString)")
        let lowerCase = world.apps.appending(path: ".Mooring-update-\(UUID().uuidString.lowercased())")
        let otherName = world.apps.appending(path: ".Mooring-update-notes")
        let withApp = world.apps.appending(path: ".Mooring-update-\(UUID().uuidString).app")
        let otherApp = world.apps.appending(path: "Other.app")
        for folder in [uuidCopy, lowerCase, otherName, withApp, otherApp] {
            try manager.createDirectory(at: folder, withIntermediateDirectories: true)
        }
        let rig = Rig(world: world)
        rig.mounts = ["/", "/Volumes/Mooring", mount.path, world.cache.path + "-other/update-1/dmg.x"]

        await rig.updater.launch()

        #expect(world.calls() == ["hdiutil|detach|\(mount.path)|"])
        #expect(!manager.fileExists(atPath: download.path))
        #expect(manager.fileExists(atPath: otherCache.path))
        #expect(!manager.fileExists(atPath: uuidCopy.path))
        for kept in [lowerCase, otherName, withApp, otherApp, world.bundle] {
            #expect(manager.fileExists(atPath: kept.path), "\(kept.lastPathComponent)")
        }
        #expect(rig.events.lines == ["clear notice"])
    }

    // MARK: Relaunch and quit

    @Test func theRelaunchNoticeIsScheduledBeforeTerminateAndClearedAtLaunch() async throws {
        let rig = try Rig(world: UpdateWorld())
        try await rig.ready("0.6.1")
        let staged = try #require(rig.world.staged().first)
        let mode = try FileManager.default.attributesOfItem(atPath: rig.world.bundle.path)[.posixPermissions] as? Int
        rig.updater.relaunch()
        try await waitUntil { rig.events.lines.last == "terminate" }
        #expect(rig.events.lines == [
            "swap \(staged.lastPathComponent) Mooring.app", "notice 0.6.1", "relaunch 4242 Mooring.app", "terminate",
        ])
        // The old bundle went once the swap was done; the new one keeps the old one's mode.
        #expect(rig.world.staged().isEmpty)
        #expect(try FileManager.default.attributesOfItem(atPath: rig.world.bundle.path)[.posixPermissions] as? Int == mode)
        #expect(UpdateWorld.digest(of: rig.world.bundle) == UpdateWorld.digest(of: rig.world.image.appending(path: "Mooring.app")))
        #expect(rig.preferences.appUpdatePending == "0.6.1")

        let next = Rig(world: rig.world, app: SemVer(0, 6, 1))
        await next.updater.launch()
        #expect(next.events.lines.first == "clear notice")
        #expect(RelaunchNotice.id == "app-update-relaunch")
        let request = RelaunchNotice.request(version: SemVer(0, 6, 1))
        #expect(request.identifier == "app-update-relaunch")
        #expect(request.content.title == "Mooring did not open again")
        #expect(request.content.body == "Mooring 0.6.1 is installed. Open it from the Applications folder.")
        #expect((request.trigger as? UNTimeIntervalNotificationTrigger)?.timeInterval == 30)
    }

    @Test func laterLeavesTheStagedCopyAndQuitFinishesTheSwap() async throws {
        let rig = try Rig(world: UpdateWorld())
        try await rig.ready("0.6.1")
        let staged = try #require(rig.world.staged().first)
        await rig.updater.finishAtQuit()
        #expect(rig.events.lines == ["swap \(staged.lastPathComponent) Mooring.app"])
        #expect(rig.world.staged().isEmpty)
        #expect(rig.preferences.appUpdatePending == "0.6.1")
        let info = try #require(NSDictionary(contentsOf: rig.world.bundle.appending(path: "Contents/Info.plist")))
        #expect(info["CFBundleShortVersionString"] as? String == "0.6.1")
    }

    @Test func quitWithNothingStagedSwapsNothing() async throws {
        let rig = try Rig(world: UpdateWorld())
        try rig.world.publish("0.6.1")
        await rig.updater.check(manual: true)
        let before = rig.world.bundleDigest()
        await rig.updater.finishAtQuit()
        #expect(rig.events.lines.isEmpty)
        #expect(rig.world.bundleDigest() == before)
    }

    @Test func aSwapThatFailsSaysSoWithTheCopyLines() async throws {
        let rig = try Rig(world: UpdateWorld())
        try await rig.ready("0.6.1")
        // The app was moved away meanwhile: nothing to swap with.
        try FileManager.default.removeItem(at: rig.world.bundle)
        rig.updater.relaunch()
        try await waitUntil { if case .failed = rig.updater.state { true } else { false } }
        guard case .failed(let failure) = rig.updater.state else {
            Issue.record("\(rig.updater.state)")
            return
        }
        #expect(failure.message == "Cannot replace Mooring in \(rig.world.apps.path): No such file or directory. Update by hand:")
        #expect(failure.byHand)
        #expect(!rig.events.lines.contains("terminate"))
        #expect(rig.world.staged().isEmpty)
    }

    @Test func theFirstLaunchAfterAnUpdateShowsUpdatedToOnceAndTheUpdateAgentBannerWhenTheAgentIsOlder() async throws {
        let world = try UpdateWorld(app: "0.6.1")
        let first = Rig(world: world, app: SemVer(0, 6, 1))
        first.preferences.appUpdatePending = "0.6.1"
        first.preferences.appUpdateCheckedAt = Date(timeIntervalSince1970: 1)
        await first.updater.launch()
        #expect(first.updater.updatedTo == SemVer(0, 6, 1))
        #expect(first.updater.state == .idle)
        #expect(AppUpdateState.updatedLine(SemVer(0, 6, 1)) == "Updated to 0.6.1")

        let second = AppUpdater(
            setup: .init(
                app: SemVer(0, 6, 1), bundleID: UpdateWorld.bundleID, bundle: world.bundle, cache: world.cache,
                tools: world.tools, runner: ProcessToolRunner(environment: [:]), checker: FakeCodeChecker(),
                finisher: RecordingFinisher(events: first.events), notice: RecordingNotice(events: first.events),
                pid: 1, mounts: { [] }
            ),
            preferences: first.preferences, locateGh: { nil }, blocker: { nil }, terminate: {}
        )
        await second.launch()
        #expect(second.updatedTo == nil)

        // An agent older than the updated app gets the 0.5 Update Agent banner (the fixtures' agent is 0.5.0).
        let banners = MenuBanners.evaluate(
            state: .waiting(1),
            wm: try ContractFiles.decode(WmStatus.self, "wm-status-v1.json") { _ in },
            agent: try ContractFiles.decode(AgentStatus.self, "status-v1.json") { _ in },
            watchdog: nil, availability: .ready, version: SemVer(0, 6, 1),
            setup: SetupStep.allCases.map { SetupStepState(step: $0, status: .done) }, doctorErrors: 0,
            now: Date()
        )
        #expect(banners.contains { $0.button == "Update Agent" && $0.action == .settings(.agent, .updateAgent) })
    }

    @Test func aPendingVersionThatDidNotArriveShowsNothing() async throws {
        let rig = try Rig(world: UpdateWorld())
        rig.preferences.appUpdatePending = "0.6.1"
        await rig.updater.launch()
        #expect(rig.updater.updatedTo == nil)
        #expect(rig.preferences.appUpdatePending == nil)
    }

    @Test func anEarlierUpToDateCheckShowsAtLaunch() async throws {
        let rig = try Rig(world: UpdateWorld())
        let at = Date(timeIntervalSince1970: 1_795_000_000)
        rig.preferences.appUpdateCheckedAt = at
        await rig.updater.launch()
        #expect(rig.updater.state == .upToDate(checkedAt: at))
    }

    // MARK: What the About section shows

    @Test func eachStateHasItsLineAndButton() {
        let app = SemVer(0, 6, 0)
        let release = Self.release("0.6.1")
        let at = Date(timeIntervalSince1970: 1_795_000_000)
        let rows: [(AppUpdateState, String, AppUpdateButton?)] = [
            (.idle, "Mooring 0.6.0", .check),
            (.checking, "Checking for updates", nil),
            (.upToDate(checkedAt: at), "Mooring is up to date (checked \(Ages.clock(at)))", .check),
            (.available(release), "Mooring 0.6.1 is available", .update(SemVer(0, 6, 1))),
            (.verifying(release), "Checking the download", nil),
            (.ready(release), "Mooring 0.6.1 is ready", .relaunch),
            (.failed(UpdateFailure(message: "Boom.", release: nil)), "Boom.", .tryAgain),
            (.needsGh(UpdateFailureText.ghMissing), UpdateFailureText.ghMissing, .openTools),
        ]
        for (state, line, button) in rows {
            #expect(state.line(app: app, now: at.addingTimeInterval(60)) == line)
            #expect(state.button == button)
        }
        #expect(AppUpdateState.downloading(release, bytes: 10).button == .stop)
        #expect(AppUpdateButton.update(SemVer(0, 6, 1)).title == "Update to 0.6.1")
        #expect(AppUpdateButton.check.title == "Check for Updates")
        #expect(AppUpdateButton.tryAgain.title == "Try Again")
        #expect(AppUpdateButton.openTools.title == "Open Tools")
        #expect(AppUpdateButton.relaunch.title == "Relaunch")
        #expect(AppUpdateButton.stop.title == "Stop")
        #expect(AppUpdateText.readyTitle(SemVer(0, 6, 1)) == "Mooring 0.6.1 is ready")
        #expect(AppUpdateText.readyMessage == "Mooring quits and opens again. The agent keeps running.")
    }

    @Test func theMenuOffersUpdateMooringWhileAnUpdateIsAvailable() throws {
        let banners = MenuBanners.evaluate(
            state: .waiting(1),
            wm: try ContractFiles.decode(WmStatus.self, "wm-status-v1.json") { _ in },
            agent: try ContractFiles.decode(AgentStatus.self, "status-v1.json") { _ in },
            watchdog: nil, availability: .ready, version: SemVer(0, 5, 0),
            setup: SetupStep.allCases.map { SetupStepState(step: $0, status: .done) }, doctorErrors: 0,
            now: Date(), appUpdate: SemVer(0, 6, 1)
        )
        #expect(banners.contains(MenuBanner(
            message: "Mooring 0.6.1 is available", button: "Update Mooring", action: .settings(.general, .updateApp),
            isUpdate: true
        )))
    }

    // MARK: The staged copy at the swap

    enum Tamper: String, CaseIterable, Sendable {
        /// A file inside changed, which breaks the seal.
        case changedFile
        /// The folder was replaced by a link to another copy.
        case symlink
        /// Others can write into it.
        case mode
    }

    private static func tamper(_ how: Tamper, _ rig: Rig, _ staged: URL) throws {
        let manager = FileManager.default
        switch how {
        case .changedFile:
            try Data("another launcher".utf8).write(to: staged.appending(path: "Contents/MacOS/Mooring"))
            rig.checker.set { url in
                url.lastPathComponent.hasPrefix(".Mooring-update-") ? .fail("a sealed resource is missing or invalid") : .pass
            }
        case .symlink:
            let elsewhere = rig.world.root.url.appending(path: "elsewhere", directoryHint: .isDirectory)
            try manager.moveItem(at: staged, to: elsewhere)
            try manager.createSymbolicLink(at: staged, withDestinationURL: elsewhere)
        case .mode:
            try manager.setAttributes([.posixPermissions: 0o777], ofItemAtPath: staged.path)
        }
    }

    @Test(arguments: Tamper.allCases)
    func aStagedCopyChangedAfterLaterIsNotSwappedInAtQuit(how: Tamper) async throws {
        let rig = try Rig(world: UpdateWorld())
        try await rig.ready("0.6.1")
        let staged = try #require(rig.world.staged().first)
        let before = rig.world.bundleDigest()
        try Self.tamper(how, rig, staged)

        await rig.updater.finishAtQuit()

        #expect(rig.events.lines.isEmpty, "\(how)")
        #expect(rig.world.bundleDigest() == before)
        #expect(rig.world.staged().isEmpty)
        #expect(rig.preferences.appUpdatePending == nil)
        #expect(rig.updater.state.line(app: SemVer(0, 5, 0)) == UpdateFailureText.notTrusted)
    }

    @Test func aStagedCopyChangedAfterLaterIsNotSwappedInByRelaunch() async throws {
        let rig = try Rig(world: UpdateWorld())
        try await rig.ready("0.6.1")
        let staged = try #require(rig.world.staged().first)
        let before = rig.world.bundleDigest()
        let checksBefore = rig.checker.checked.count
        try Self.tamper(.changedFile, rig, staged)

        rig.updater.relaunch()
        try await waitUntil { if case .failed = rig.updater.state { true } else { false } }

        #expect(rig.checker.checked.count == checksBefore + 1)
        #expect(rig.events.lines.isEmpty)
        #expect(rig.world.bundleDigest() == before)
        #expect(rig.world.staged().isEmpty)
    }

    @Test func relaunchIsRefusedWhileAnotherActionRuns() async throws {
        let rig = try Rig(world: UpdateWorld())
        try await rig.ready("0.6.1")
        #expect(rig.updater.showsReadyAlert)
        rig.blocker = "An install of the agent is running"
        // The alert waits until nothing else runs; the row's Relaunch says why it is off.
        #expect(!rig.updater.showsReadyAlert)
        #expect(rig.updater.blockedReason == "Another action is running")
        rig.updater.relaunch()
        try await Task.sleep(for: .milliseconds(200))
        #expect(rig.events.lines.isEmpty)
        #expect(rig.updater.state == .ready(Self.release("0.6.1")))
        #expect(rig.world.staged().count == 1)
        rig.blocker = nil
        #expect(rig.updater.showsReadyAlert)
    }

    // MARK: Smaller cases

    @Test func aDownloadFolderThatCannotBeMadeSaysSoWithTryAgain() async throws {
        let rig = try Rig(world: UpdateWorld())
        try rig.world.publish("0.6.1")
        await rig.updater.check(manual: true)
        // A file where the cache folder should be.
        try FileManager.default.removeItem(at: rig.world.cache)
        try Data("x".utf8).write(to: rig.world.cache)
        await rig.updater.download()
        guard case .failed(let failure) = rig.updater.state else {
            Issue.record("\(rig.updater.state)")
            return
        }
        #expect(failure.message.hasPrefix("Cannot write the download folder: "))
        #expect(failure.message.hasSuffix("."))
        #expect(!failure.byHand)
        #expect(failure.release == Self.release("0.6.1"))
        #expect(rig.updater.state.button == .tryAgain)
    }

    @Test func signedOutDuringTheDownloadOffersTryAgain() async throws {
        let rig = try Rig(world: UpdateWorld())
        try rig.world.publish("0.6.1")
        await rig.updater.check(manual: true)
        try rig.world.answer("download.exit", "4")
        await rig.updater.download()
        #expect(rig.updater.state == .needsGh(UpdateFailureText.signedOut))
        #expect(rig.updater.state.button == .tryAgain)
        #expect(rig.world.downloads().isEmpty)
    }

    @Test func aNewerReleaseClearsTheReadyAlertOfTheOlderCopy() async throws {
        let rig = try Rig(world: UpdateWorld())
        try await rig.ready("0.6.1")
        #expect(rig.updater.readyAlert == Self.release("0.6.1"))
        try rig.world.publish("0.6.2")
        await rig.updater.check(manual: false)
        #expect(rig.updater.readyAlert == nil)
        #expect(!rig.updater.showsReadyAlert)
    }

    @Test func aCheckOnAnotherDayNamesTheDay() {
        let now = Date(timeIntervalSince1970: 1_795_400_000)
        let earlier = now.addingTimeInterval(-3 * 86_400)
        #expect(AppUpdateState.upToDate(checkedAt: earlier).line(app: SemVer(0, 6, 0), now: now)
            == "Mooring is up to date (checked \(Ages.moment(earlier, now: now)))")
        #expect(Ages.moment(earlier, now: now) != Ages.clock(earlier))
        let today = now.addingTimeInterval(-60)
        #expect(AppUpdateState.upToDate(checkedAt: today).line(app: SemVer(0, 6, 0), now: now)
            == "Mooring is up to date (checked \(Ages.clock(today)))")
    }

    enum ImageApp: String, CaseIterable, Sendable {
        case symlink, otherName, file
    }

    @Test(arguments: ImageApp.allCases)
    func theImageMustHoldARealMooringApp(kind: ImageApp) async throws {
        let rig = try Rig(world: UpdateWorld())
        try rig.world.publish("0.6.1")
        let manager = FileManager.default
        let app = rig.world.image.appending(path: "Mooring.app")
        switch kind {
        case .symlink:
            let real = rig.world.root.url.appending(path: "real.app", directoryHint: .isDirectory)
            try manager.moveItem(at: app, to: real)
            try manager.createSymbolicLink(at: app, withDestinationURL: real)
        case .otherName:
            try manager.moveItem(at: app, to: rig.world.image.appending(path: "Teth3r.app"))
        case .file:
            try manager.removeItem(at: app)
            try Data("x".utf8).write(to: app)
        }
        await rig.updater.check(manual: true)
        await rig.updater.download()
        #expect(rig.updater.state.line(app: SemVer(0, 5, 0)) == UpdateFailureText.notOneApp, "\(kind)")
        #expect(rig.checker.checked.isEmpty)
        #expect(!rig.world.calls().contains { $0.hasPrefix("ditto|") })
    }

    @Test func aCopyStagedWhileTheSweepWaitsOnAMountIsKept() async throws {
        let world = try UpdateWorld()
        let download = world.cache.appending(path: "update-0.6.1-\(UUID().uuidString)")
        let mount = download.appending(path: "dmg.q7I6Jl")
        try FileManager.default.createDirectory(at: mount, withIntermediateDirectories: true)
        let fresh = world.apps.appending(path: ".Mooring-update-\(UUID().uuidString)")
        // The detach takes long enough for an update to stage a copy meanwhile.
        try world.answer("detach.mkdir", fresh.path)
        let rig = Rig(world: world)
        rig.mounts = [mount.path]
        await rig.updater.launch()
        #expect(FileManager.default.fileExists(atPath: fresh.path))
    }

    // MARK: Quitting

    /// Answers `pass` for the staged copy only after `delay`; every other path at once.
    private static func slowOnStaged(_ delay: TimeInterval) -> @Sendable (URL) -> CodeCheckResult {
        { url in
            if url.lastPathComponent.hasPrefix(".Mooring-update-") { Thread.sleep(forTimeInterval: delay) }
            return .pass
        }
    }

    @Test func relaunchLeavesNothingForTheQuitOnceItsSwapIsDone() async throws {
        let rig = try Rig(world: UpdateWorld())
        try await rig.ready("0.6.1")
        rig.updater.relaunch()
        try await waitUntil { rig.events.lines.last == "terminate" }
        // terminate asks the delegate, which must answer at once: nothing is left to finish.
        #expect(!rig.updater.finishesAtQuit)
        await rig.updater.finishAtQuit()
        #expect(rig.events.lines.filter { $0.hasPrefix("swap ") }.count == 1)
    }

    @Test func quitWaitsAtMostTheCapThenQuitsWithoutTheSwap() async throws {
        let rig = try Rig(world: UpdateWorld(), quitCheckLimit: .milliseconds(300))
        try await rig.ready("0.6.1")
        let before = rig.world.bundleDigest()
        rig.checker.set(Self.slowOnStaged(3))
        let clock = ContinuousClock()
        let started = clock.now
        await rig.updater.finishAtQuit()
        #expect(clock.now - started < .seconds(2))
        #expect(rig.events.lines.isEmpty)
        #expect(rig.world.bundleDigest() == before)
        #expect(rig.world.staged().isEmpty)
        #expect(rig.preferences.appUpdatePending == nil)
    }

    @Test func aQuitDuringRelaunchWaitsForItsSwapAndLeavesTheQuitToTheQuit() async throws {
        let checker = FakeCodeChecker()
        let rig = try Rig(world: UpdateWorld(), checker: checker)
        try await rig.ready("0.6.1")
        let staged = try #require(rig.world.staged().first)
        checker.set(Self.slowOnStaged(0.4))
        rig.updater.relaunch()
        #expect(rig.updater.finishesAtQuit)
        await rig.updater.finishAtQuit()
        #expect(rig.events.lines == ["swap \(staged.lastPathComponent) Mooring.app", "notice 0.6.1", "relaunch 4242 Mooring.app"])
        #expect(rig.preferences.appUpdatePending == "0.6.1")
        try await Task.sleep(for: .milliseconds(200))
        // The app is quitting already: Relaunch does not ask for a second terminate.
        #expect(!rig.events.lines.contains("terminate"))
    }

    @Test func relaunchDuringTheQuitCheckSwapsOnce() async throws {
        let checker = FakeCodeChecker()
        let rig = try Rig(world: UpdateWorld(), checker: checker)
        try await rig.ready("0.6.1")
        checker.set(Self.slowOnStaged(0.4))
        let quit = Task { await rig.updater.finishAtQuit() }
        try await waitUntil { if case .installing = rig.updater.state { true } else { false } }
        #expect(rig.updater.finishesAtQuit)
        rig.updater.relaunch()
        await quit.value
        try await Task.sleep(for: .milliseconds(200))
        #expect(rig.events.lines.filter { $0.hasPrefix("swap ") }.count == 1)
        #expect(!rig.events.lines.contains { $0.hasPrefix("relaunch ") })
        #expect(rig.preferences.appUpdatePending == "0.6.1")
    }
}

/// The mount points the sweep sees, read off the main actor.
final class MountList: @unchecked Sendable {
    private let lock = NSLock()
    private var stored: [String] = []

    var paths: [String] {
        get { lock.withLock { stored } }
        set { lock.withLock { stored = newValue } }
    }
}

extension AppUpdaterTests {
    // MARK: Automatic updates

    @Test func automaticUpdatesDownloadAndRelaunchOnceNoSessionRuns() async throws {
        let rig = try Rig(world: UpdateWorld())
        rig.preferences.appUpdatesAutomatic = true
        rig.knobs.idle = false
        rig.sleepsAllowed = 2                    // two idle rechecks, then the test ends the wait
        try rig.world.publish("0.6.1")
        await rig.updater.check(manual: false)
        await #expect(throws: CancellationError.self) { try await rig.updater.installAutomatically() }
        #expect(rig.updater.state == .ready(Self.release("0.6.1")))
        #expect(rig.sleeps == [AppUpdater.idleRecheck, AppUpdater.idleRecheck, AppUpdater.idleRecheck])
        #expect(!rig.events.lines.contains("terminate"))

        rig.knobs.idle = true
        try await rig.updater.installAutomatically()
        try await waitUntil { rig.events.lines.last == "terminate" }
    }

    @Test func manualUpdatesOnlySayWhatIsOut() async throws {
        let rig = try Rig(world: UpdateWorld())
        try rig.world.publish("0.6.1")
        await rig.updater.check(manual: false)
        try await rig.updater.installAutomatically()
        #expect(rig.updater.state == .available(Self.release("0.6.1")))
    }

    @Test func anAutomaticCheckThatCannotRunSaysWhy() async throws {
        let rig = try Rig(world: UpdateWorld())
        rig.ghFound = false
        await rig.updater.check(manual: false)
        #expect(rig.updater.state == .needsGh(UpdateFailureText.ghMissing))

        rig.ghFound = true
        try rig.world.answer("view.exit", "4")
        await rig.updater.check(manual: false)
        #expect(rig.updater.state == .needsGh(UpdateFailureText.signedOut))
    }
}
