import AppKit
import WMKit

/// The question before the administrator prompt. Cancel is the default (Return) and Esc cancels.
enum LidConfirmAlert {
    /// True when the owner chose to continue.
    @MainActor
    static func run() -> Bool {
        let confirm = LidText.confirm
        let alert = NSAlert()
        alert.messageText = confirm.title
        alert.informativeText = confirm.text
        let cancel = alert.addButton(withTitle: confirm.cancelTitle)
        alert.addButton(withTitle: confirm.actionTitle)
        cancel.keyEquivalent = "\r"
        let escape = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
            guard event.window == alert.window, event.keyCode == 53 else { return event }
            NSApp.stopModal(withCode: .alertFirstButtonReturn)
            return nil
        }
        defer { escape.map(NSEvent.removeMonitor) }
        NSApp.activate(ignoringOtherApps: true)
        return alert.runModal() == .alertSecondButtonReturn
    }
}
