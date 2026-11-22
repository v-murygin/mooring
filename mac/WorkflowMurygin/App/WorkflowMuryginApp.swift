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
                .services(services)
        }
        .menuBarExtraStyle(.menu)

        Settings {
            SettingsRoot()
                .services(services)
        }
    }
}
