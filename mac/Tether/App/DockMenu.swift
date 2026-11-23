import AppKit
import WMKit

/// The Dock icon's menu while the icon shows: Open Panel, Start or Stop Agent (Try Again while
/// launchd did not answer), Settings.
enum DockMenu {
    @MainActor
    static func make(_ services: AppServices) -> NSMenu? {
        guard services.environment != .notConfigured else { return nil }
        let commands = services.menu
        let menu = NSMenu()
        menu.autoenablesItems = false
        menu.addItem(ActionItem("Open Panel") { commands.openPanel() })
        let start = ActionItem("Start Agent", enabled: !commands.locked && !commands.startBlocked) {
            commands.startAgent()
        }
        let stop = ActionItem("Stop Agent…", enabled: !commands.locked) { commands.stopAgent() }
        switch commands.agentItems {
        case .running: menu.addItem(stop)
        case .stopped: menu.addItem(start)
        case .startStop, .unavailable:
            menu.addItem(start)
            menu.addItem(stop)
        case .unknown:
            menu.addItem(ActionItem(MenuAgentItems.unknownLine, enabled: false) {})
            menu.addItem(ActionItem(MenuAgentItems.tryAgain) { commands.tryAgain() })
        }
        menu.addItem(.separator())
        menu.addItem(ActionItem("Settings…") { commands.showSettings() })
        return menu
    }
}

/// A menu item that runs a closure.
private final class ActionItem: NSMenuItem {
    private let handler: @MainActor () -> Void

    init(_ title: String, enabled: Bool = true, handler: @escaping @MainActor () -> Void) {
        self.handler = handler
        super.init(title: title, action: #selector(fire), keyEquivalent: "")
        target = self
        isEnabled = enabled
    }

    required init(coder: NSCoder) {
        handler = {}
        super.init(coder: coder)
    }

    /// AppKit calls menu actions on the main thread.
    @objc private func fire() {
        let handler = handler
        MainActor.assumeIsolated { handler() }
    }
}
