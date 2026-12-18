import Darwin
import Foundation
import Observation
import os

/// Puts a verified copy in place of the app and opens it again: the real swap and waiter, or a
/// recorder in fixture mode.
@MainActor
public protocol UpdateFinishing {
    func swap(_ staged: URL, with current: URL) throws
    func relaunch(pid: Int32, bundle: URL) throws
}

public struct LiveUpdateFinisher: UpdateFinishing {
    public init() {}

    public func swap(_ staged: URL, with current: URL) throws {
        try BundleSwap.swap(staged, with: current)
    }

    public func relaunch(pid: Int32, bundle: URL) throws {
        try RelaunchWaiter.spawn(pid: pid, bundle: bundle)
    }
}

/// Records the swap and the relaunch instead of doing them: fixture mode.
@MainActor
public final class RecordingUpdateFinisher: UpdateFinishing {
    public private(set) var recorded: [String] = []

    public init() {}

    public func swap(_ staged: URL, with current: URL) throws {
        recorded.append("swap \(staged.path) \(current.path)")
    }

    public func relaunch(pid: Int32, bundle: URL) throws {
        recorded.append("relaunch \(pid) \(bundle.path)")
    }
}

/// The app's own update through gh: check the latest release, download it, check it against
/// Mooring's Developer ID on the image and again once staged beside the app, and swap it in on
/// Relaunch or at quit. The app never asks the network itself and never sees gh's token.
@MainActor
@Observable
public final class AppUpdater {
    public struct Setup {
        public var app: SemVer
        public var bundleID: String
        /// The app's own bundle, the one the swap replaces.
        public var bundle: URL
        /// `~/Library/Caches/<bundle id>`: downloads go into `update-<version>-<uuid>` inside it.
        public var cache: URL
        public var tools: UpdateTools
        public var runner: any ToolRunning
        public var checker: any CodeChecking
        public var finisher: any UpdateFinishing
        public var notice: any RelaunchNoticing
        public var pid: Int32
        public var mounts: @Sendable () -> [String]

        public init(
            app: SemVer, bundleID: String, bundle: URL, cache: URL, tools: UpdateTools, runner: any ToolRunning,
            checker: any CodeChecking, finisher: any UpdateFinishing, notice: any RelaunchNoticing,
            pid: Int32 = getpid(), mounts: @escaping @Sendable () -> [String] = UpdateSweep.mountedPaths
        ) {
            self.app = app
            self.bundleID = bundleID
            self.bundle = bundle
            self.cache = cache
            self.tools = tools
            self.runner = runner
            self.checker = checker
            self.finisher = finisher
            self.notice = notice
            self.pid = pid
            self.mounts = mounts
        }
    }

    public static let firstCheck: Duration = .seconds(60)
    public static let checkInterval: Duration = .seconds(86_400)
    /// How often an automatic update that waits for the sessions to end looks again.
    public static let idleRecheck: Duration = .seconds(300)

    public private(set) var state: AppUpdateState = .idle
    /// Set by the first launch after an update, for that launch only.
    public private(set) var updatedTo: SemVer?
    /// The release whose ready alert waits to be shown.
    public private(set) var readyAlert: AppRelease?

    @ObservationIgnored private let setup: Setup
    @ObservationIgnored private let preferences: Preferences
    @ObservationIgnored private let locateGh: @MainActor () -> URL?
    @ObservationIgnored private let blocker: @MainActor () -> String?
    /// No session runs: an automatic update may relaunch the app and restart the agent.
    @ObservationIgnored private let idle: @MainActor () -> Bool
    @ObservationIgnored private let terminate: @MainActor () -> Void
    @ObservationIgnored private let now: () -> Date
    @ObservationIgnored private let sleep: @Sendable (Duration) async throws -> Void
    /// The verified copy beside the app, while `state` is ready.
    @ObservationIgnored private var staged: URL?
    @ObservationIgnored private var download: Task<Void, Never>?
    /// Relaunch's check and swap, on its way.
    @ObservationIgnored private var installing: Task<Void, Never>?
    /// Set once the app quits: the quit's own reply ends it, nothing asks to terminate again.
    @ObservationIgnored private var quitting = false
    /// The new copy is in place; what is left is only the relaunch.
    @ObservationIgnored private var swappedIn = false
    /// How long a quit waits for the staged copy's check; past it the app quits without the swap.
    @ObservationIgnored private let quitCheckLimit: Duration

    public init(
        setup: Setup,
        preferences: Preferences,
        locateGh: @escaping @MainActor () -> URL?,
        blocker: @escaping @MainActor () -> String?,
        terminate: @escaping @MainActor () -> Void,
        quitCheckLimit: Duration = .seconds(15),
        idle: @escaping @MainActor () -> Bool = { true },
        now: @escaping () -> Date = Date.init,
        sleep: @escaping @Sendable (Duration) async throws -> Void = { try await Task.sleep(for: $0) }
    ) {
        self.quitCheckLimit = quitCheckLimit
        self.setup = setup
        self.preferences = preferences
        self.locateGh = locateGh
        self.blocker = blocker
        self.idle = idle
        self.terminate = terminate
        self.now = now
        self.sleep = sleep
    }

    public var availableVersion: SemVer? { state.available }

    /// What keeps Check and Update off right now; nil when they can run.
    public var blockedReason: String? {
        blocker() == nil ? nil : UpdateFailureText.busy
    }

    // MARK: Launch

    /// First thing at launch: removes the relaunch notice, notes an update that just arrived and
    /// clears what a killed update left behind.
    public func launch() async {
        setup.notice.clear()
        if let pending = preferences.appUpdatePending {
            preferences.appUpdatePending = nil
            if SemVer(pending) == setup.app {
                updatedTo = setup.app
                preferences.appUpdateCheckedAt = nil
            }
        }
        if let checked = preferences.appUpdateCheckedAt {
            state = .upToDate(checkedAt: checked)
        }
        await UpdateSweep.run(
            cache: setup.cache, bundleParent: setup.bundle.deletingLastPathComponent(),
            hdiutil: setup.tools.hdiutil, runner: setup.runner, mounts: setup.mounts
        )
    }

    /// A check a minute after launch, then every 24 hours while the app runs; ends when the task
    /// is cancelled.
    public func runSchedule() async {
        do {
            try await sleep(Self.firstCheck)
            while !Task.isCancelled {
                await check(manual: false)
                try await installAutomatically()
                try await sleep(Self.checkInterval)
            }
        } catch {
            return
        }
    }

    /// With automatic updates on: download what the check found, then relaunch onto it once no
    /// session runs, looking again every `idleRecheck` while one does.
    func installAutomatically() async throws {
        guard preferences.appUpdatesAutomatic else { return }
        if case .available = state { await download() }
        while case .ready = state, !idle() {
            try await sleep(Self.idleRecheck)
        }
        if case .ready = state, preferences.appUpdatesAutomatic { relaunch() }
    }

    // MARK: Check

    /// Asks gh for the latest release. An automatic check that fails on the network changes
    /// nothing on screen, but one that cannot run at all (gh missing or signed out) says why, so
    /// updates never stop in silence; a manual one shows every failure.
    public func check(manual: Bool) async {
        guard !state.isWorking else { return }
        if blocker() != nil {
            if manual { state = .failed(UpdateFailure(message: UpdateFailureText.busy, release: nil)) }
            return
        }
        guard let gh = locateGh() else {
            if manual || Self.quiet(state) { state = .needsGh(UpdateFailureText.ghMissing) }
            return
        }
        let before = state
        state = .checking
        let result = await setup.runner.run(
            gh, ["release", "view", "-R", VersionCheck.releaseRepo, "--json", "tagName,isDraft,isPrerelease,assets"],
            timeout: .seconds(30)
        )
        let outcome = Self.verdict(result, app: setup.app)
        switch outcome {
        case .success(.upToDate):
            if case .ready = before {
                state = before
            } else {
                let at = now()
                preferences.appUpdateCheckedAt = at
                state = .upToDate(checkedAt: at)
            }
        case .success(.available(let version, let dmg, let sha, let size)):
            preferences.appUpdateCheckedAt = nil
            let release = AppRelease(version: version, dmg: dmg, sha: sha, size: size)
            if case .ready(let stagedRelease) = before, stagedRelease.version >= version {
                state = before
            } else {
                // Only the newest verified copy is ever beside the app.
                removeStaged()
                state = .available(release)
            }
        case .success(.noAssets(let tag)):
            state = manual ? .failed(UpdateFailure(message: UpdateFailureText.noAssets(tag: tag), release: nil)) : before
        case .failure(let failed):
            if case .needsGh = failed.state, Self.quiet(before) {
                state = failed.state
            } else {
                state = manual ? failed.state : before
            }
        }
    }

    /// A state an automatic check may replace with why it cannot run: nothing on offer or on its way.
    private static func quiet(_ state: AppUpdateState) -> Bool {
        switch state {
        case .idle, .upToDate, .needsGh: true
        default: false
        }
    }

    private static func verdict(_ result: ToolResult, app: SemVer) -> Result<ReleaseVerdict, StateFailure> {
        if let failure = ghFailure(result, release: nil) { return .failure(StateFailure(failure)) }
        guard let release = try? JSONDecoder().decode(GhRelease.self, from: result.stdout) else {
            return .failure(StateFailure(.failed(UpdateFailure(message: UpdateFailureText.unreadable, release: nil))))
        }
        return .success(ReleaseVerdict.evaluate(release, app: app))
    }

    /// The state a failed gh run leads to; nil when it succeeded.
    private static func ghFailure(_ result: ToolResult, release: AppRelease?) -> AppUpdateState? {
        if result.launchFailure != nil { return .needsGh(UpdateFailureText.ghMissing) }
        if result.timedOut {
            return .failed(UpdateFailure(message: UpdateFailureText.network("gh did not finish in time"), release: release))
        }
        guard result.exit != 0 else { return nil }
        switch UpdateFailureText.gh(exit: result.exit, stderr: result.stderr) {
        case .signedOut: return .needsGh(UpdateFailureText.signedOut)
        case .notVisible: return .failed(UpdateFailure(message: UpdateFailureText.notVisible, release: release))
        case .network(let text): return .failed(UpdateFailure(message: text, release: release))
        }
    }

    private struct StateFailure: Error {
        let state: AppUpdateState
        init(_ state: AppUpdateState) { self.state = state }
    }

    // MARK: Download

    /// Downloads, checks and stages the release on offer (or the one whose download failed).
    public func download() async {
        let release: AppRelease
        switch state {
        case .available(let offered): release = offered
        case .failed(let failure) where failure.release != nil: release = failure.release!
        default: return
        }
        if blocker() != nil {
            state = .failed(UpdateFailure(message: UpdateFailureText.busy, release: release))
            return
        }
        guard let gh = locateGh() else {
            state = .needsGh(UpdateFailureText.ghMissing)
            return
        }
        removeStaged()
        let task = Task { await self.fetch(release, gh: gh) }
        download = task
        await task.value
        download = nil
    }

    /// Ends a download on its way; the update is offered again.
    public func stop() {
        guard case .downloading = state else { return }
        download?.cancel()
    }

    private enum StepFailure: Error {
        case failed(UpdateFailure)
        /// gh is missing or signed out: the fix is in Tools.
        case needsGh(String)
        case cancelled
    }

    private func fetch(_ release: AppRelease, gh: URL) async {
        state = .downloading(release, bytes: 0)
        let folder = setup.cache.appending(
            path: "update-\(release.version)-\(UUID().uuidString)", directoryHint: .isDirectory
        )
        var stagedCopy: URL?
        do {
            do {
                try FileManager.default.createDirectory(
                    at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700]
                )
            } catch {
                throw fail(UpdateFailureText.cannotWriteDownload(error.localizedDescription), release)
            }
            try await fetchAssets(release, gh: gh, into: folder)
            state = .verifying(release)
            let dmg = folder.appending(path: release.dmg)
            try await checkSum(release, folder: folder)
            try await accepted(["-a", "-vv", "-t", "open", "--context", "context:primary-signature", dmg.path])
            let mount = try await attach(dmg, in: folder)
            do {
                let app = try oneApp(on: mount)
                try await checkApp(app, release: release)
                stagedCopy = try await stage(app, release: release)
            } catch {
                await detach(mount)
                throw error
            }
            await detach(mount)
            guard let copy = stagedCopy else { throw StepFailure.cancelled }
            try await checkApp(copy, release: release)
            try? FileManager.default.removeItem(at: folder)
            staged = copy
            state = .ready(release)
            readyAlert = release
        } catch {
            try? FileManager.default.removeItem(at: folder)
            if let stagedCopy { try? FileManager.default.removeItem(at: stagedCopy) }
            switch error as? StepFailure {
            case .failed(let failure)?: state = .failed(failure)
            case .needsGh(let text)?: state = .needsGh(text)
            case .cancelled?, nil: state = .available(release)
            }
        }
    }

    /// gh writes the DMG at its final name and grows it, so its size on disk is the progress.
    private func fetchAssets(_ release: AppRelease, gh: URL, into folder: URL) async throws {
        let dmg = folder.appending(path: release.dmg)
        let poll = Task { @MainActor [weak self] in
            while !Task.isCancelled {
                let size = (try? FileManager.default.attributesOfItem(atPath: dmg.path)[.size] as? Int) ?? 0
                if case .downloading(release, _) = self?.state { self?.state = .downloading(release, bytes: size) }
                try? await Task.sleep(for: .milliseconds(500))
            }
        }
        defer { poll.cancel() }
        let result = await setup.runner.run(
            gh,
            ["release", "download", release.tag, "-R", VersionCheck.releaseRepo, "-p", release.dmg, "-p", release.sha,
             "-D", folder.path],
            timeout: .seconds(600)
        )
        if result.cancelled || Task.isCancelled { throw StepFailure.cancelled }
        switch Self.ghFailure(result, release: release) {
        case .failed(let failure)?: throw StepFailure.failed(failure)
        case .needsGh(let text)?: throw StepFailure.needsGh(text)
        default: return
        }
    }

    private func fail(_ message: String, _ release: AppRelease?, byHand: Bool = false) -> StepFailure {
        .failed(UpdateFailure(message: message, release: release, byHand: byHand))
    }

    private func checkSum(_ release: AppRelease, folder: URL) async throws {
        let damaged = fail(UpdateFailureText.damaged, release)
        let sumFile = folder.appending(path: release.sha)
        guard let size = try? FileManager.default.attributesOfItem(atPath: sumFile.path)[.size] as? Int,
              size <= 4096,
              let text = try? String(contentsOf: sumFile, encoding: .utf8),
              let expected = Sha256File.expected(text, dmg: release.dmg)
        else { throw damaged }
        let dmg = folder.appending(path: release.dmg)
        let digest = await Task.detached { try? Sha256File.digest(of: dmg) }.value
        guard digest == expected else { throw damaged }
    }

    /// spctl's verdict on a DMG or an app; anything but a notarized Developer ID stops the update.
    private func accepted(_ arguments: [String]) async throws {
        let result = await setup.runner.run(setup.tools.spctl, arguments, timeout: .seconds(120))
        if result.cancelled { throw StepFailure.cancelled }
        guard UpdateTools.spctlAccepts(result) else { throw fail(UpdateFailureText.notTrusted, currentRelease) }
    }

    private var currentRelease: AppRelease? {
        switch state {
        case .downloading(let release, _), .verifying(let release): release
        default: nil
        }
    }

    private func attach(_ dmg: URL, in folder: URL) async throws -> URL {
        let result = await setup.runner.run(
            setup.tools.hdiutil,
            ["attach", "-nobrowse", "-readonly", "-noautoopen", "-mountrandom", folder.path, "-plist", dmg.path],
            timeout: .seconds(180)
        )
        if result.cancelled { throw StepFailure.cancelled }
        guard result.exit == 0, !result.timedOut, let point = UpdateTools.mountPoint(attachPlist: result.stdout) else {
            throw fail(UpdateFailureText.cannotOpen, currentRelease)
        }
        let mount = URL(fileURLWithPath: point, isDirectory: true)
        // The image is mounted inside the download folder and nowhere else.
        guard mount.deletingLastPathComponent().resolvingSymlinksInPath().path
            == folder.resolvingSymlinksInPath().path
        else {
            await detach(mount)
            throw fail(UpdateFailureText.cannotOpen, currentRelease)
        }
        return mount
    }

    private func detach(_ mount: URL) async {
        let result = await setup.runner.run(setup.tools.hdiutil, ["detach", mount.path], timeout: .seconds(60))
        if result.exit != 0 {
            Self.logger.error("hdiutil detach failed (exit \(result.exit)); the next launch detaches it")
        }
    }

    /// The image holds one app, a real `Mooring.app` folder: `ditto` and the swap only ever see a
    /// real bundle, never a link or a file.
    private func oneApp(on mount: URL) throws -> URL {
        let names = (try? FileManager.default.contentsOfDirectory(atPath: mount.path)) ?? []
        let app = mount.appending(path: "Mooring.app", directoryHint: .isDirectory)
        guard names.filter({ $0.hasSuffix(".app") }) == ["Mooring.app"], Self.isRealFolder(app) else {
            throw fail(UpdateFailureText.notOneApp, currentRelease)
        }
        return app
    }

    private static func isRealFolder(_ url: URL) -> Bool {
        var info = stat()
        return lstat(url.path, &info) == 0 && (info.st_mode & S_IFMT) == S_IFDIR
    }

    /// The staged copy is still the one checked: a real folder of this user that only this user can
    /// reach into, sealed by Mooring's Developer ID with the release's version and bundle id.
    private func checkStagedAgain(_ copy: URL, release: AppRelease) async throws {
        var info = stat()
        guard lstat(copy.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFDIR, info.st_uid == getuid(),
              info.st_mode & 0o777 == 0o700
        else { throw fail(UpdateFailureText.notTrusted, release) }
        try await checkApp(copy, release: release)
    }

    /// Mooring's Developer ID and identifier in the signature, notarized for Gatekeeper, and the
    /// version and bundle id the release promised.
    private func checkApp(_ app: URL, release: AppRelease) async throws {
        let notTrusted = fail(UpdateFailureText.notTrusted, release)
        let checker = setup.checker
        let requirement = CodeRequirement.developerID(identifier: setup.bundleID)
        let signature = await Task.detached { checker.check(app, requirement: requirement) }.value
        guard signature == .pass else { throw notTrusted }
        try await accepted(["-a", "-vv", "-t", "exec", app.path])
        let info = NSDictionary(contentsOf: app.appending(path: "Contents/Info.plist"))
        guard info?["CFBundleShortVersionString"] as? String == release.version.description,
              info?["CFBundleIdentifier"] as? String == setup.bundleID
        else { throw notTrusted }
    }

    /// Copies the app beside the running one, on the same volume, under a hidden name without
    /// `.app`: LaunchServices registers any `.app` there within seconds, and a second registered
    /// Mooring could answer the app's links.
    private func stage(_ app: URL, release: AppRelease) async throws -> URL {
        let parent = setup.bundle.deletingLastPathComponent()
        guard Darwin.access(parent.path, W_OK) == 0 else {
            throw fail(
                UpdateFailureText.cannotReplace(folder: parent.path, reason: String(cString: strerror(errno))),
                release, byHand: true
            )
        }
        let copy = parent.appending(path: ".Mooring-update-\(UUID().uuidString)", directoryHint: .isDirectory)
        let result = await setup.runner.run(setup.tools.ditto, [app.path, copy.path], timeout: .seconds(600))
        guard result.exit == 0, !result.timedOut, !result.cancelled else {
            try? FileManager.default.removeItem(at: copy)
            if result.cancelled { throw StepFailure.cancelled }
            let reason = result.stderr.split(whereSeparator: \.isNewline).last.map(String.init)
                ?? "ditto exited with \(result.exit)"
            throw fail(UpdateFailureText.cannotReplace(folder: parent.path, reason: reason), release, byHand: true)
        }
        // Only this user can reach into it until the swap.
        try? FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: copy.path)
        return copy
    }

    private func removeStaged() {
        if let staged { try? FileManager.default.removeItem(at: staged) }
        staged = nil
        readyAlert = nil
        if case .ready = state { state = .idle }
    }

    // MARK: Relaunch and quit

    /// The ready alert waits while another action runs; the row's Relaunch says why it is off.
    public var showsReadyAlert: Bool {
        readyAlert != nil && blocker() == nil
    }

    public func dismissReadyAlert() {
        readyAlert = nil
    }

    /// Whether quitting now has a swap to finish first: one staged, or Relaunch's on its way. Once
    /// the swap is done there is nothing left, so Relaunch's own terminate is answered at once.
    public var finishesAtQuit: Bool {
        switch state {
        case .ready: true
        case .installing: !swappedIn
        default: false
        }
    }

    /// Checks the staged copy again and swaps it in, leaves the relaunch notice in case the app does
    /// not come back, starts the waiter and quits. Refused while another action runs: quitting
    /// would cut it off.
    public func relaunch() {
        guard case .ready(let release) = state, blocker() == nil else { return }
        state = .installing(release)
        readyAlert = nil
        let notice = setup.notice
        installing = Task {
            guard await install(release) else { return }
            await notice.schedule(version: release.version)
            do {
                try setup.finisher.relaunch(pid: setup.pid, bundle: setup.bundle)
            } catch {
                Self.logger.error("the relaunch waiter did not start: \(error.localizedDescription)")
            }
            if !quitting { terminate() }
        }
    }

    /// Stops a download on its way, so its tools stop too; what it leaves is cleared at the next
    /// launch.
    public func cancelForQuit() {
        download?.cancel()
    }

    /// At quit: a staged copy (Later) goes in place once it passes its check again, or Relaunch's
    /// swap on its way finishes; nothing else runs. Either waits at most `quitCheckLimit`, then the
    /// app quits without the swap and the next launch clears the copy.
    public func finishAtQuit() async {
        quitting = true
        cancelForQuit()
        switch state {
        case .ready(let release):
            // Relaunch now sees an install on its way and stays out.
            state = .installing(release)
            _ = await install(release, within: quitCheckLimit)
        case .installing:
            if let installing { _ = await Self.within(quitCheckLimit) { await installing.value } }
        default:
            break
        }
    }

    private func install(_ release: AppRelease, within limit: Duration? = nil) async -> Bool {
        guard let staged else { return false }
        let manager = FileManager.default
        let folder = setup.bundle.deletingLastPathComponent().path
        let check: @MainActor @Sendable () async -> UpdateFailure? = { [self] in
            do {
                try await checkStagedAgain(staged, release: release)
                return nil
            } catch {
                if case StepFailure.failed(let failure) = error { return failure }
                return UpdateFailure(message: UpdateFailureText.notTrusted, release: release)
            }
        }
        let checked: UpdateFailure?? = if let limit { await Self.within(limit, check) } else { await check() }
        // Past the limit the check counts as failed: the copy is not swapped in.
        let failure = checked ?? UpdateFailure(message: UpdateFailureText.notTrusted, release: release)
        if let failure {
            try? manager.removeItem(at: staged)
            self.staged = nil
            state = .failed(failure)
            return false
        }
        let mode = (try? manager.attributesOfItem(atPath: setup.bundle.path)[.posixPermissions] as? Int) ?? 0o755
        try? manager.setAttributes([.posixPermissions: mode], ofItemAtPath: staged.path)
        do {
            try setup.finisher.swap(staged, with: setup.bundle)
        } catch {
            let reason = (error as? BundleSwapError)?.reason ?? error.localizedDescription
            try? manager.removeItem(at: staged)
            self.staged = nil
            state = .failed(UpdateFailure(
                message: UpdateFailureText.cannotReplace(folder: folder, reason: reason),
                release: release, byHand: true
            ))
            return false
        }
        // The old bundle now sits at the staged path.
        try? manager.removeItem(at: staged)
        self.staged = nil
        swappedIn = true
        preferences.appUpdatePending = release.version.description
        return true
    }

    /// `work`'s answer, or nil once `limit` has passed; work that cannot stop, such as a signature
    /// check, goes on unwaited.
    private static func within<T: Sendable>(
        _ limit: Duration, _ work: @escaping @MainActor @Sendable () async -> T
    ) async -> T? {
        let once = Once<T?>()
        return await withCheckedContinuation { continuation in
            once.continuation = continuation
            let job = Task { @MainActor in once.resume(await work()) }
            Task { @MainActor in
                try? await Task.sleep(for: limit)
                job.cancel()
                once.resume(nil)
            }
        }
    }

    @MainActor
    private final class Once<T: Sendable> {
        var continuation: CheckedContinuation<T, Never>?

        func resume(_ value: T) {
            continuation?.resume(returning: value)
            continuation = nil
        }
    }

    private static let logger = Logger(
        subsystem: Bundle.main.bundleIdentifier ?? AppIdentity.bundleID, category: "update"
    )
}
