import Foundation

/// The question before the jobs switch to this copy's launcher. The action is the default:
/// the owner asked for this restart a moment ago.
public enum LauncherConfirm {
    private static let restarts =
        "The agent and the watchdog restart once. Sessions keep running in tmux and the panel reconnects in a few seconds. "

    /// `install --launcher <own>`, with `--watchdog` while its plist is there.
    public static func command(ownLauncher: URL, watchdog: Bool) -> WmCommand {
        .install(watchdog: watchdog, launcher: .use(ownLauncher))
    }

    public static func make(cli: String, command: WmCommand) -> CommandConfirm {
        CommandConfirm(
            title: "Update Login Items?",
            intro: restarts + "macOS then shows \"App Background Activity\" for Mooring.",
            command: ([cli] + command.argv).joined(separator: " "), confirm: "Update", defaultsToCancel: false
        )
    }
}
