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

    init(environment: AppEnvironment) {
        self.environment = environment
        let defaults = environment.defaultsSuiteName.flatMap(UserDefaults.init(suiteName:)) ?? .standard
        preferences = Preferences(defaults: defaults)
        router = SettingsRouter(tab: preferences.settingsTab)
        opener = SettingsOpener(router: router)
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
    }
}
