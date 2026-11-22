import Foundation
import SwiftUI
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
    let pairFlow: PairFlow
    let loginItem: LoginItem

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
        runner = ActionRunner(status: status)
        pairFlow = PairFlow(status: status, runner: runner)
        loginItem = LoginItem(canChange: environment.registersLoginItem)
        if environment != .notConfigured {
            status.start()
        }
    }

    private static func statusStore(_ environment: AppEnvironment) -> StatusStore {
        let home = FileManager.default.homeDirectoryForCurrentUser
        switch environment {
        case .live(let stateDir):
            let sshAuthSock = ProcessInfo.processInfo.environment["SSH_AUTH_SOCK"]
            let locate = {
                WmLocator.locate(home: home).map {
                    WmClient(wm: $0, home: home, user: NSUserName(), sshAuthSock: sshAuthSock)
                }
            }
            return StatusStore(
                stateDir: stateDir, client: locate(), isAlive: StatusStore.processIsAlive, relocate: locate
            )
        case .fixture(let fixture):
            // The fake wm also answers the shell command, so a fixture runs nothing real.
            let locate = {
                FileManager.default.isExecutableFile(atPath: fixture.wm.path)
                    ? WmClient(
                        wm: fixture.wm, home: home, user: NSUserName(), sshAuthSock: nil, shell: fixture.wm
                    )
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
            .environment(services.pairFlow)
            .environment(services.loginItem)
    }
}
