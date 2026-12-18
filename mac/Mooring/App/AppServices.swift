import AppKit
import Foundation
import SwiftUI
import SystemConfiguration
import UserNotifications
import WMKit

/// Every service the app runs, built once per launch and handed to the views
/// through the environment.
@MainActor
final class AppServices {
    let environment: AppEnvironment
    let preferences: Preferences
    let router: SettingsRouter
    let opener: SettingsOpener
    let status: StatusStore
    let config: ConfigStore
    let doctor: DoctorStore
    let tools: ToolsStore
    let runner: ActionRunner
    let accountSwitcher: AccountSwitcher
    let pairFlow: PairFlow
    let joinFlow: JoinFlow
    let renameFlow: RenameFlow
    let lid: RemoteAccess
    let launcher: LauncherStore
    let loginItem: LoginItem
    let menu: MenuCommands
    let logs: LogStore
    let notifier: HealthNotifier
    let handoffNotifier: HandoffNotifier
    let poster: any NotificationPosting
    /// A fixture's checks answer from its scenario, never from a real signature.
    let codeChecker: any CodeChecking
    let updater: AppUpdater
    private var updates: Task<Void, Never>?
    private let notificationResponder: NotificationResponder?

    init(environment: AppEnvironment) {
        self.environment = environment
        let defaults = environment.defaultsSuiteName.flatMap(UserDefaults.init(suiteName:)) ?? .standard
        preferences = Preferences(defaults: defaults)
        router = SettingsRouter(tab: preferences.settingsTab)
        opener = SettingsOpener(router: router)
        status = Self.statusStore(environment)
        config = ConfigStore(status: status)
        doctor = DoctorStore(status: status)
        tools = ToolsStore(status: status)
        // The output shows in its row, not over the window, so these follow a run whichever tab is open.
        runner = ActionRunner(status: status, afterRun: { [doctor, tools] command, result in
            if AgentActions.rerunsDoctor(after: command, result: result) { await doctor.run() }
            await tools.rediscover(after: command)
        })
        accountSwitcher = AccountSwitcher(status: status)
        codeChecker = environment.scenarioDir.map(ScenarioCodeChecker.init(scenario:)) ?? SecCodeChecker()
        launcher = Self.launcherStore(environment, status: status, checker: codeChecker)
        let launcher = launcher
        pairFlow = PairFlow(
            status: status, runner: runner, launcher: { launcher.choice }, blocked: { launcher.blocked }
        )
        joinFlow = JoinFlow(
            status: status, runner: runner, computerName: Self.computerName(environment),
            launcher: { launcher.choice }, blocked: { launcher.blocked }
        )
        renameFlow = RenameFlow(status: status)
        lid = Self.remoteAccess(environment)
        loginItem = LoginItem(canChange: environment.registersLoginItem)
        menu = MenuCommands(
            environment: environment, status: status, runner: runner, tools: tools, opener: self.opener,
            router: router, switcher: accountSwitcher, launcher: launcher
        )
        logs = Self.logStore(environment, preferences)
        updater = Self.appUpdater(
            environment, preferences: preferences, tools: tools, runner: runner, lid: lid, checker: codeChecker,
            status: status
        )
        let opener = opener
        let preferences = preferences
        let live = if case .live = environment { true } else { false }
        let poster: any NotificationPosting = live ? NotificationCenterPoster(center: UNUserNotificationCenter.current()) : RecordingPoster()
        self.poster = poster
        notifier = HealthNotifier(
            status: status,
            poster: poster,
            onOpen: { opener.show($0) },
            isEnabled: { preferences.notifyAgentHealth }
        )
        handoffNotifier = HandoffNotifier(
            status: status, poster: poster, store: UserDefaultsHandoffNoticedStore(defaults: defaults)
        )
        // A fixture never asks for the permission: its notices stay in the recorder.
        if live {
            let menu = menu
            let responder = NotificationResponder(
                onOpen: { opener.show($0) }, onContinue: { menu.openHandoffInTerminal(sessionID: $0) }
            )
            UNUserNotificationCenter.current().delegate = responder
            UNUserNotificationCenter.current().requestAuthorization(options: [.alert]) { _, _ in }
            notificationResponder = responder
        } else {
            notificationResponder = nil
        }
        if environment != .notConfigured {
            Task { await launcher.checkOwnLauncher() }
            status.start()
            menu.begin()
            notifier.start()
            handoffNotifier.start()
        }
    }

    /// A fixture answers the admin prompt from its scenario; a real run asks macOS.
    private static func remoteAccess(_ environment: AppEnvironment) -> RemoteAccess {
        let runner: any AdminScriptRunning
        if let scenario = environment.scenarioDir {
            runner = ScenarioLidRunner(answerFile: scenario.appending(path: "answers/lid.txt"))
        } else {
            runner = AppleScriptRunner { NSApp.activate(ignoringOtherApps: true) }
        }
        return RemoteAccess(runner: runner)
    }

    /// A fixture's Login Items switch answers from its scenario, never from ServiceManagement.
    private static func launcherStore(
        _ environment: AppEnvironment, status: StatusStore, checker: any CodeChecking
    ) -> LauncherStore {
        let reader: any LoginItemsStatusReading = environment.scenarioDir.map {
            ScenarioLoginItemsStatus(answerFile: $0.appending(path: "answers/loginitems.txt"))
        } ?? LegacyPlistStatusReader()
        let bundle = environment.bundleURL
        return LauncherStore(
            status: status, reader: reader, checker: checker, bundleURL: bundle,
            home: FileManager.default.homeDirectoryForCurrentUser,
            translocated: LauncherEligibility.isTranslocated(bundle)
        )
    }

    /// A real run updates through the system's tools and swaps the bundle; a fixture runs its
    /// scenario's fakes, keeps downloads in its own cache and only records the swap, the relaunch
    /// and the relaunch notice.
    private static func appUpdater(
        _ environment: AppEnvironment, preferences: Preferences, tools: ToolsStore, runner: ActionRunner,
        lid: RemoteAccess, checker: any CodeChecking, status: StatusStore
    ) -> AppUpdater {
        let home = FileManager.default.homeDirectoryForCurrentUser
        let live = if case .live = environment { true } else { false }
        let scenario = environment.scenarioDir
        let caches = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
        let setup = AppUpdater.Setup(
            app: AppIdentity.version,
            bundleID: AppIdentity.bundleID,
            bundle: environment.bundleURL,
            cache: scenario.map { $0.appending(path: "cache", directoryHint: .isDirectory) }
                ?? caches.appending(path: AppIdentity.bundleID, directoryHint: .isDirectory),
            tools: scenario.map(UpdateTools.scenario) ?? .system,
            runner: ProcessToolRunner(environment: UpdateTools.environment(home: home)),
            checker: checker,
            finisher: live ? LiveUpdateFinisher() : RecordingUpdateFinisher(),
            notice: live ? RelaunchNotice(center: UNUserNotificationCenter.current()) : RecordingRelaunchNotice()
        )
        return AppUpdater(
            setup: setup,
            preferences: preferences,
            locateGh: { [tools] in
                if let scenario {
                    let gh = scenario.appending(path: "bin/gh")
                    return ToolLocator.isExecutableFile(gh) ? gh : nil
                }
                // The gh that `mooring tools` found, else the first on the launchd PATH.
                if let path = tools.report?.tools.first(where: { $0.id == "gh" && $0.found })?.path {
                    let row = URL(fileURLWithPath: path)
                    if ToolLocator.isExecutableFile(row) { return row }
                }
                return ToolLocator.locate(names: ["gh"], home: home)
            },
            blocker: { [runner, lid] in
                runner.lockReason ?? (lid.working || lid.confirming ? UpdateFailureText.busy : nil)
            },
            // From the run loop, not from inside the main-actor job that asks: a terminate answered
            // later runs a modal loop, and the job that would reply waits behind the asking one.
            terminate: {
                if live { NSApp.perform(#selector(NSApplication.terminate(_:)), with: nil, afterDelay: 0) }
            },
            // An automatic update relaunches the app and restarts the agent only with no session live.
            idle: { [status] in (status.agent?.sessionsLive ?? 0) == 0 }
        )
    }

    /// At launch: clears the relaunch notice and what a killed update left, then checks a minute
    /// after launch and every day. A fixture checks only when `answers/update.txt` says `check`
    /// (or `download`, which also downloads), at once, so a capture shows the result.
    func startUpdates() {
        guard environment != .notConfigured, updates == nil else { return }
        let updater = updater
        let live = if case .live = environment { true } else { false }
        let action = environment.scenarioDir
            .flatMap { try? String(contentsOf: $0.appending(path: "answers/update.txt"), encoding: .utf8) }?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        updates = Task {
            await updater.launch()
            if let version = updater.updatedTo {
                await afterAppUpdate(version)
            }
            if live {
                await updater.runSchedule()
                return
            }
            if action == "check" || action == "download" { await updater.check(manual: true) }
            if action == "download" { await updater.download() }
        }
    }

    private static let appleSilicon: Bool = {
        #if arch(arm64)
        true
        #else
        false
        #endif
    }()

    /// The first launch after an update: the agent built into the old copy still runs, so it is
    /// restarted onto the new one; an automatic update says it happened.
    private func afterAppUpdate(_ version: SemVer) async {
        await status.refresh()
        if status.builtInUse(appBundle: environment.bundleURL) == .inUse,
           status.agent?.agentVersion != version.description {
            _ = await runner.run(.ctl(.restart), key: .agent(.updateAgent), title: "Restart the agent on Mooring \(version)")
        }
        if preferences.appUpdatesAutomatic {
            await poster.post(HealthNotice(
                id: "updated", title: "Mooring updated to \(version)",
                body: "The app and its agent run \(version).", opens: .general
            ))
        }
    }

    /// The Computer Name from System Settings > General > Sharing; a fixture's Mac is a MacBook.
    private static func computerName(_ environment: AppEnvironment) -> @MainActor () -> String {
        if case .fixture = environment { return { "MacBook" } }
        return { SCDynamicStoreCopyComputerName(nil, nil) as String? ?? "" }
    }

    private static func logStore(_ environment: AppEnvironment, _ preferences: Preferences) -> LogStore {
        let home = FileManager.default.homeDirectoryForCurrentUser
        switch environment {
        case .live(let stateDir):
            return LogStore(
                stateFolder: stateDir,
                logsFolder: home.appending(path: "Library/Logs", directoryHint: .isDirectory),
                configFolder: home.appending(path: ".config/workflow-murygin", directoryHint: .isDirectory),
                preferences: preferences
            )
        case .fixture(let fixture):
            // A scenario keeps every log in its state folder and its config beside it.
            return LogStore(
                stateFolder: fixture.stateDir,
                logsFolder: fixture.stateDir,
                configFolder: fixture.stateDir.deletingLastPathComponent().appending(path: "config"),
                preferences: preferences
            )
        case .notConfigured:
            let temp = FileManager.default.temporaryDirectory
            return LogStore(stateFolder: temp, logsFolder: temp, configFolder: temp, preferences: preferences)
        }
    }

    private static func statusStore(_ environment: AppEnvironment) -> StatusStore {
        let home = FileManager.default.homeDirectoryForCurrentUser
        switch environment {
        case .live(let stateDir):
            let sshAuthSock = ProcessInfo.processInfo.environment["SSH_AUTH_SOCK"]
            let builtInURL = BuiltInAgent.mooring(appBundle: environment.bundleURL)
            // The built-in agent is arm64 only: an Intel Mac runs this app's x86_64 slice and uv's agent.
            let builtInFound = Self.appleSilicon && ToolLocator.isExecutableFile(builtInURL)
            let client = { (wm: URL) in WmClient(wm: wm, home: home, user: NSUserName(), sshAuthSock: sshAuthSock) }
            // With no mooring installed the one this app carries runs the setup.
            let locate = { (WmLocator.locate(home: home) ?? (builtInFound ? builtInURL : nil)).map(client) }
            return StatusStore(
                stateDir: stateDir, client: locate(), isAlive: StatusStore.processIsAlive, relocate: locate,
                builtIn: builtInFound ? { client(builtInURL) } : nil
            )
        case .fixture(let fixture):
            let locate = {
                FileManager.default.isExecutableFile(atPath: fixture.wm.path)
                    ? WmClient(wm: fixture.wm, home: home, user: NSUserName(), sshAuthSock: nil)
                    : nil
            }
            let frozen = FixtureClock.read(stateDir: fixture.stateDir)
            return StatusStore(
                stateDir: fixture.stateDir, client: locate(), now: { frozen ?? Date() },
                isAlive: { _ in true }, relocate: locate
            )
        case .notConfigured:
            return StatusStore(
                stateDir: FileManager.default.temporaryDirectory, client: nil, isAlive: { _ in false }
            )
        }
    }

    /// The menu bar item's binding. Only the system writes false through it, when the owner
    /// Cmd-drags the item out; if that leaves no icon, the both-off alert asks afterwards.
    func menuBarInserted() -> Binding<Bool> {
        guard environment != .notConfigured else { return .constant(false) }
        let preferences = preferences
        return Binding(
            get: { preferences.showInMenuBar },
            set: { [weak self] in self?.menuBarInsertionChanged($0) }
        )
    }

    private func menuBarInsertionChanged(_ inserted: Bool) {
        let asks = !inserted && VisibilityRule.asksAfterDragOut(
            showInMenuBar: preferences.showInMenuBar, showInDock: preferences.showInDock
        )
        preferences.showInMenuBar = inserted
        guard asks else { return }
        let preferences = preferences
        DispatchQueue.main.async {
            preferences.showInMenuBar = VisibilityRule.showInMenuBar(after: BothOffAlert.run())
        }
    }

    static func forThisLaunch() -> AppServices {
        #if DEBUG
        let allowOverrides = true
        #else
        let allowOverrides = false
        #endif
        let environment = AppEnvironment.resolve(
            defaults: .standard,
            home: FileManager.default.homeDirectoryForCurrentUser,
            allowOverrides: allowOverrides
        )
        return AppServices(environment: environment)
    }
}

extension View {
    func services(_ services: AppServices) -> some View {
        environment(services.preferences)
            .environment(services.router)
            .environment(services.opener)
            .environment(services.status)
            .environment(services.config)
            .environment(services.doctor)
            .environment(services.tools)
            .environment(services.runner)
            .environment(services.accountSwitcher)
            .environment(services.pairFlow)
            .environment(services.joinFlow)
            .environment(services.renameFlow)
            .environment(services.lid)
            .environment(services.launcher)
            .environment(services.loginItem)
            .environment(services.menu)
            .environment(services.logs)
            .environment(services.updater)
    }
}
