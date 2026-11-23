import Foundation

/// What the lid keep-awake says: the state row, the confirm, the measured line and the menu line.
public enum LidText {
    public static let enableButton = "Stay Awake with Lid Closed…"
    public static let undoButton = "Undo…"
    public static let unknownHelp = "tether did not read this Mac's sleep setting"

    public static func row(_ state: LidState) -> String {
        switch state {
        case .sleeps: "Lid: the Mac sleeps when you close it"
        case .awake: "Lid: the Mac stays awake when you close it, on battery too (pmset disablesleep 1)"
        case .unknown: "Lid: not known"
        }
    }

    /// Measured on the owner's MacBook.
    public static let measured = """
        Measured on this MacBook: with the lid closed it slept within seconds, on battery and on power, \
        even with keep awake on; with "Stay Awake with Lid Closed" on it kept running with no pause, \
        on power and on battery.
        """

    public static let closedDisplayLink = "About closed-display mode"
    public static let closedDisplayURL = URL(string: "https://support.apple.com/en-us/102501")!

    public static let menuLine = "Stays awake with the lid closed"

    /// The menu says it only on a laptop that has sleep disabled.
    public static func menuShows(_ power: PowerFacts?) -> Bool {
        power?.isLaptop == true && power?.sleepDisabled == true
    }

    public struct Confirm: Equatable, Sendable {
        public let title: String
        public let text: String
        public let actionTitle: String
        public let cancelTitle: String
        /// Return cancels; the owner reads before pressing.
        public let defaultIsCancel: Bool
    }

    /// The only explanation the owner gets: macOS then shows its own generic prompt.
    public static let confirm = Confirm(
        title: "Keep This Mac Awake with the Lid Closed?",
        text: """
            Your Mac will not sleep when you close the lid, also on battery, until you undo it here. \
            A closed MacBook in a bag or on a soft surface can overheat, and on battery it runs until \
            the battery is empty. Next, macOS asks you to allow administrator access for Tether - it \
            changes only this one sleep setting.
            """,
        actionTitle: "Continue",
        cancelTitle: "Cancel",
        defaultIsCancel: true
    )

    public static func changeFailed(_ message: String) -> String {
        "Could not change the setting: " + message
    }

    public static func notChanged(_ said: String) -> String {
        said.isEmpty ? "The setting did not change." : "The setting did not change: " + said
    }
}
