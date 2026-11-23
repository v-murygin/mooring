import Foundation

/// The question before the jobs switch to or from Tether's launcher. The action is the default:
/// the owner asked for this restart a moment ago.
public enum LauncherConfirm {
    private static let restarts =
        "The agent and the watchdog restart once. Sessions keep running in tmux and the panel reconnects in a few seconds. "

    /// `install --launcher <own>` or `install --no-launcher`, with `--watchdog` while its plist is there.
    public static func command(_ direction: LauncherDirection, ownLauncher: URL, watchdog: Bool) -> WmCommand {
        switch direction {
        case .toLauncher: .install(watchdog: watchdog, launcher: .use(ownLauncher))
        case .toWm: .install(watchdog: watchdog, launcher: .noLauncher)
        }
    }

    public static func make(_ direction: LauncherDirection, cli: String, command: WmCommand) -> CommandConfirm {
        let text = ([cli] + command.argv).joined(separator: " ")
        switch direction {
        case .toLauncher:
            return CommandConfirm(
                title: "Update Login Items?",
                intro: restarts + "macOS then shows \"App Background Activity\" for Tether.",
                command: text, confirm: "Update", defaultsToCancel: false
            )
        case .toWm:
            return CommandConfirm(
                title: "Start the Agent Without Tether?",
                intro: restarts + "macOS then lists them as tether.",
                command: text, confirm: "Start Without Tether", defaultsToCancel: false
            )
        }
    }
}
