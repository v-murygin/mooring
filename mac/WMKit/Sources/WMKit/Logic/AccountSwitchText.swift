/// The words of switching the active Claude account from the app.
public enum AccountSwitchText {
    /// The question before a switch. `buttons` are in order; the first is the default.
    public struct Confirm: Equatable, Sendable {
        public let title: String
        public let message: String
        public let buttons: [String]
    }

    public static func confirm(name: String, autoRunning: Bool) -> Confirm {
        var message = "This changes the Claude account of every Claude Code session on this Mac, "
            + "also the ones running now."
        if autoRunning {
            message += " Auto-switch is on and may switch again when a limit is near."
        }
        return Confirm(title: "Switch to \(name)?", message: message, buttons: ["Switch", "Cancel"])
    }

    /// The menu's header line while the switch runs.
    public static func header(name: String) -> String {
        "Switching to \(name)"
    }

    public static func failure(_ message: String) -> String {
        "Switch failed: \(message)"
    }

    public static func menuFootnote(canSwitch: Bool) -> String {
        canSwitch
            ? "The menu lists each agent's accounts and switches Claude's; so do Claude Code's page and the panel."
            : "The menu lists each agent's accounts; switch Claude's in the panel."
    }

    /// An agent that cannot switch leaves the switching to the panel.
    public static func keepsPanelButton(canSwitch: Bool) -> Bool {
        !canSwitch
    }
}
