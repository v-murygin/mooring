import SwiftUI
import WMKit

@main
struct WorkflowMuryginApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate

    var body: some Scene {
        let services = delegate.services

        Window(AppIdentity.name, id: KeepaliveWindow.id) {
            if services.environment == .notConfigured {
                DebugNotConfigured()
            } else {
                KeepaliveView(services: services)
            }
        }
        .defaultLaunchBehavior(.presented)
        .restorationBehavior(.disabled)
        .windowStyle(.hiddenTitleBar)
        .windowResizability(.contentSize)
        .handlesExternalEvents(matching: ["*"])
        .commandsRemoved()

        MenuBarExtra(isInserted: services.menuBarInserted()) {
            MenuContent()
                .services(services)
        } label: {
            MenuBarLabel()
        }
        .menuBarExtraStyle(.window)

        Settings {
            SettingsRoot()
                .services(services)
        }

        #if DEBUG
        Window(AppIdentity.name, id: MenuWindow.id) {
            MenuContent()
                .services(services)
        }
        .defaultLaunchBehavior(.suppressed)
        .restorationBehavior(.disabled)
        .windowResizability(.contentSize)
        .handlesExternalEvents(matching: [])
        .commandsRemoved()
        #endif
    }
}

/// An ordinary window with the menu's content, shown only in fixture mode with
/// `-wmMenuWindow YES`, so the menu can be captured.
enum MenuWindow {
    static let id = "menu-window"
}
