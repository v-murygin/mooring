import Foundation
import Observation

/// The two privileged scripts of remote access. The only value put into them is the account's
/// short name, and only after it matched `validUser`.
public enum RemoteAccessScripts {
    public static let sudoersPath = "/etc/sudoers.d/mooring"
    /// A macOS short name: letters, digits, `_`, `.` and `-`, starting with a letter or `_`.
    static func isValidUser(_ user: String) -> Bool {
        user.range(of: #"^[A-Za-z_][A-Za-z0-9_.-]{0,31}$"#, options: .regularExpression) != nil
    }

    /// The rule the agent's `sudo -n` needs: these two commands and nothing else.
    public static func rule(user: String) -> String {
        "\(user) ALL=(root) NOPASSWD: /usr/bin/pmset -a disablesleep 0, /usr/bin/pmset -a disablesleep 1"
    }

    /// Writes the rule through `visudo -c` into `sudoersPath`; nil for a name that does not match.
    public static func install(user: String) -> String? {
        guard isValidUser(user) else { return nil }
        let shell = "f=$(/usr/bin/mktemp) && /bin/echo '\(rule(user: user))' > \\\"$f\\\" && "
            + "/usr/sbin/visudo -cf \\\"$f\\\" && "
            + "/usr/bin/install -m 0440 -o root -g wheel \\\"$f\\\" \(sudoersPath); "
            + "r=$?; /bin/rm -f \\\"$f\\\"; exit $r"
        return """
            do shell script "\(shell)" with prompt "Mooring wants to keep this Mac reachable with the lid closed." with administrator privileges
            """
    }

    /// Removes the rule and lets the Mac sleep again, in case the agent was holding it awake.
    public static let remove = """
        do shell script "/bin/rm -f \(sudoersPath) && /usr/bin/pmset -a disablesleep 0" with prompt "Mooring wants to remove its permission to change sleep." with administrator privileges
        """
}

/// What remote access says in Settings and in the menu.
public enum RemoteAccessText {
    public static let explanation = """
        With the lid closed a MacBook sleeps and nothing runs: keep awake cannot prevent it. \
        Remote access keeps this Mac awake with the lid closed, so you can walk away and start \
        sessions from the panel or Telegram. It lets the Mac sleep again under the battery floor \
        or when the Mac runs hot, and turns the display off when you close the lid.
        """
    public static let allowButton = "Allow Mooring to Change Sleep…"
    public static let removeButton = "Remove Permission…"
    public static let granted = "Mooring may change sleep (/etc/sudoers.d/mooring)"
    public static let missing = "Mooring needs your permission once to change sleep"
    /// The one line Settings shows; `explanation` is its help.
    public static let summary = "Keeps this Mac awake with the lid closed, so sessions start from the panel or Telegram."
    public static let closedDisplayLink = "About closed-display mode"
    public static let closedDisplayURL = URL(string: "https://support.apple.com/en-us/102501")!

    /// The status line, the same in Settings and the menu.
    public static func line(_ remote: RemoteAccessState?) -> String {
        guard let remote else { return "Not reported yet" }
        switch remote.state.value {
        case .on?: return "Available remotely - the lid can be closed"
        case .waiting?: return "Waiting for a session - the Mac sleeps with the lid closed"
        case .pausedBattery?: return "Paused - battery under \(remote.batteryFloor)%"
        case .pausedHot?: return "Paused - the Mac is running hot"
        case .needsPermission?: return "Needs permission - the Mac sleeps with the lid closed"
        case .off?: return "Off - the Mac sleeps with the lid closed"
        case nil: return remote.state.text
        }
    }

    /// The menu's short form of `line`: the item's title already says Remote Access.
    public static func menuLine(_ remote: RemoteAccessState?) -> String {
        guard let remote else { return "Not reported yet" }
        switch remote.state.value {
        case .on?: return "On · lid can be closed"
        case .waiting?: return "Waiting for a session"
        case .pausedBattery?: return "Paused · battery under \(remote.batteryFloor)%"
        case .pausedHot?: return "Paused · running hot"
        case .needsPermission?: return "Needs permission"
        case .off?: return "Off"
        case nil: return remote.state.text
        }
    }

    /// The menu shows the line whenever remote access is set.
    public static func menuShows(_ remote: RemoteAccessState?) -> Bool {
        guard let mode = remote?.mode.value else { return false }
        return mode != .off
    }

    public struct Confirm: Equatable, Sendable {
        public let title: String
        public let text: String
        public let actionTitle: String
        public let cancelTitle: String
    }

    /// Said before macOS shows its own generic prompt.
    public static let confirm = Confirm(
        title: "Allow Mooring to Keep This Mac Awake with the Lid Closed?",
        text: """
            Mooring adds a rule that lets it run two commands without a password: let this Mac \
            sleep, and keep it awake. Nothing else. A closed MacBook in a bag can run warm; Mooring \
            lets it sleep under the battery floor or when it runs hot. Next, macOS asks you to \
            allow administrator access.
            """,
        actionTitle: "Continue",
        cancelTitle: "Cancel"
    )

    public static func changeFailed(_ message: String) -> String {
        "Could not change the permission: " + message
    }

    public static let notChanged = "The permission did not change."
}

/// The one-time permission remote access needs. Each change asks macOS for administrator
/// access; whether the rule is there is always read again afterwards.
@MainActor
@Observable
public final class RemoteAccess {
    public private(set) var confirming = false
    public private(set) var working = false
    public private(set) var granted: Bool
    public private(set) var message: String?

    @ObservationIgnored private let isGranted: @MainActor () -> Bool
    @ObservationIgnored private let runner: any AdminScriptRunning
    @ObservationIgnored private let user: String

    public init(
        user: String = NSUserName(), runner: any AdminScriptRunning,
        isGranted: @escaping @MainActor () -> Bool = {
            FileManager.default.fileExists(atPath: RemoteAccessScripts.sudoersPath)
        }
    ) {
        self.user = user
        self.runner = runner
        self.isGranted = isGranted
        granted = isGranted()
    }

    public func refresh() {
        granted = isGranted()
    }

    public func askToAllow() {
        guard !granted, !working else { return }
        message = nil
        confirming = true
    }

    public func cancelConfirm() {
        confirming = false
    }

    /// Runs the install the confirm asked for; without the confirm nothing runs.
    public func confirmAllow() async {
        guard confirming else { return }
        confirming = false
        guard let script = RemoteAccessScripts.install(user: user) else {
            message = RemoteAccessText.changeFailed("this account's name cannot go in a sudoers rule")
            return
        }
        await change(script, wanted: true)
    }

    /// Removing is the safe direction: it goes straight to the system prompt.
    public func remove() async {
        guard granted else { return }
        await change(RemoteAccessScripts.remove, wanted: false)
    }

    private func change(_ script: String, wanted: Bool) async {
        guard !working else { return }
        working = true
        message = nil
        switch await runner.run(script) {
        case .cancelled:
            break
        case .failed(let text):
            message = RemoteAccessText.changeFailed(text)
        case .done:
            refresh()
            if granted != wanted {
                message = RemoteAccessText.notChanged
            }
        }
        working = false
    }
}
