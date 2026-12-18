import AppKit
import Observation
import WMKit

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    let services = AppServices.forThisLaunch()

    func applicationWillFinishLaunching(_ notification: Notification) {
        guard services.environment != .notConfigured else { return }
        if case .fixture(let fixture) = services.environment, let appearance = fixture.appearance {
            NSApp.appearance = NSAppearance(named: appearance == .light ? .aqua : .darkAqua)
        }
        followDockToggle()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let environment = services.environment
        guard environment != .notConfigured else {
            NSApp.activate(ignoringOtherApps: true)
            return
        }
        services.startUpdates()
        if environment.registersLoginItem {
            registerLoginItemOnFirstLaunch()
        }
        let preferences = services.preferences
        let fixtureTab: SettingsTab? = if case .fixture(let fixture) = environment {
            fixture.openSettings
        } else {
            nil
        }
        let launchTab = VisibilityRule.onLaunch(
            showInMenuBar: preferences.showInMenuBar, showInDock: preferences.showInDock
        )
        // A pairing link that launched the app has already asked for Connection.
        let linkTab: SettingsTab? = services.router.pendingURL == nil ? nil : .connection
        if let tab = fixtureTab ?? linkTab ?? launchTab {
            services.opener.show(tab, activation: .launch)
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        guard services.environment != .notConfigured else { return true }
        let preferences = services.preferences
        let tab = VisibilityRule.onReopen(
            showInMenuBar: preferences.showInMenuBar, showInDock: preferences.showInDock
        )
        services.opener.show(tab, activation: .granted)
        return false
    }

    func applicationDockMenu(_ sender: NSApplication) -> NSMenu? {
        DockMenu.make(services)
    }

    /// A connect request on its way is withdrawn first, so the panel stops listing it; one approved
    /// meanwhile finishes its follow-up first. Then an app update staged with Later is checked again
    /// and goes in place.
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        let join = services.joinFlow
        let updater = services.updater
        guard join.isRunning || updater.finishesAtQuit else {
            updater.cancelForQuit()
            return .terminateNow
        }
        Task {
            await join.withdraw()
            await updater.finishAtQuit()
            sender.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        services.environment == .notConfigured
    }

    /// Applies the Dock toggle now and again on every change of it.
    private func followDockToggle() {
        _ = withObservationTracking {
            NSApp.setActivationPolicy(services.preferences.showInDock ? .regular : .accessory)
        } onChange: { [weak self] in
            Task { @MainActor in self?.followDockToggle() }
        }
    }

    private func registerLoginItemOnFirstLaunch() {
        let preferences = services.preferences
        guard !preferences.didFirstLaunch else { return }
        preferences.didFirstLaunch = true
        // A failure shows in General as the login item's status.
        services.loginItem.set(true)
    }
}
