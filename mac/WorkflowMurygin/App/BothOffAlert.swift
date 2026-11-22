import AppKit
import WMKit

/// The both-off alert as a modal panel, for when no window of the app is open.
enum BothOffAlert {
    @MainActor
    static func run() -> BothOffChoice {
        let alert = NSAlert()
        alert.messageText = VisibilityRule.bothOffTitle
        alert.informativeText = VisibilityRule.bothOffMessage
        let cancel = alert.addButton(withTitle: VisibilityRule.bothOffCancel)
        alert.addButton(withTitle: VisibilityRule.bothOffConfirm)
        // Cancel is the default (Return). A button holds one key equivalent, so Esc, which
        // must cancel too, is caught while the alert is up.
        cancel.keyEquivalent = "\r"
        let escape = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
            guard event.keyCode == escapeKeyCode, event.window == alert.window else { return event }
            NSApp.stopModal(withCode: .alertFirstButtonReturn)
            return nil
        }
        defer { escape.map(NSEvent.removeMonitor) }
        // A drag in the menu bar does not activate the app.
        NSApp.activate(ignoringOtherApps: true)
        return alert.runModal() == .alertFirstButtonReturn ? .cancel : .hideBoth
    }

    private static let escapeKeyCode: UInt16 = 53
}
