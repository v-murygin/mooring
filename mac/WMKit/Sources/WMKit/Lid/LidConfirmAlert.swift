import AppKit

/// The question before the administrator prompt. Cancel is the first button, so it is the
/// default (Return); a button holds one key equivalent, so Esc is answered by `isEscape`.
@MainActor
public struct LidConfirmAlert {
    public let alert: NSAlert
    public let cancel: NSButton

    public static func make(_ confirm: RemoteAccessText.Confirm) -> LidConfirmAlert {
        let alert = NSAlert()
        alert.messageText = confirm.title
        alert.informativeText = confirm.text
        let cancel = alert.addButton(withTitle: confirm.cancelTitle)
        alert.addButton(withTitle: confirm.actionTitle)
        cancel.keyEquivalent = "\r"
        return LidConfirmAlert(alert: alert, cancel: cancel)
    }

    private static let escapeKeyCode: UInt16 = 53

    public func isEscape(keyCode: UInt16) -> Bool {
        keyCode == Self.escapeKeyCode
    }

    /// Shows the alert app-modal; true when the owner chose to continue.
    public func run() -> Bool {
        let monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [alert, cancel] event in
            guard event.window == alert.window, isEscape(keyCode: event.keyCode) else { return event }
            cancel.performClick(nil)
            return nil
        }
        defer { monitor.map(NSEvent.removeMonitor) }
        NSApp.activate(ignoringOtherApps: true)
        return alert.runModal() == .alertSecondButtonReturn
    }
}
