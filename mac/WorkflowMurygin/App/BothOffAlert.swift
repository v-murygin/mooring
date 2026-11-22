import AppKit
import WMKit

/// The both-off alert as a modal panel, for when no window of the app is open.
enum BothOffAlert {
    @MainActor
    static func run() -> BothOffChoice {
        let alert = NSAlert()
        alert.messageText = VisibilityRule.bothOffTitle
        alert.informativeText = VisibilityRule.bothOffMessage
        alert.addButton(withTitle: VisibilityRule.bothOffCancel)
        alert.addButton(withTitle: VisibilityRule.bothOffConfirm)
        // A drag in the menu bar does not activate the app.
        NSApp.activate(ignoringOtherApps: true)
        return alert.runModal() == .alertFirstButtonReturn ? .cancel : .hideBoth
    }
}
