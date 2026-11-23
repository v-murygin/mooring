/// What the owner reads before the app runs a command: the exact command text, where it
/// downloads from, and the button that runs it.
public struct CommandConfirm: Equatable, Hashable, Identifiable, Sendable {
    public static let runsAsYou =
        "Runs as you, without administrator rights. The output stays on this Mac."

    public let title: String
    public let intro: String
    /// Shown exactly as given, in a monospaced block.
    public let command: String
    public let downloads: String?
    public let site: String?
    public let footer: String
    public let confirm: String
    /// A third button that does the same another way, such as Open in Terminal.
    public let alternate: String?
    /// Cancel answers Return when true, else the confirm button does.
    public let defaultsToCancel: Bool

    public init(
        title: String,
        intro: String,
        command: String,
        downloads: String? = nil,
        site: String? = nil,
        footer: String = runsAsYou,
        confirm: String,
        alternate: String? = nil,
        defaultsToCancel: Bool = true
    ) {
        self.title = title
        self.intro = intro
        self.command = command
        self.downloads = downloads
        self.site = site
        self.footer = footer
        self.confirm = confirm
        self.alternate = alternate
        self.defaultsToCancel = defaultsToCancel
    }

    public var id: String { title + "\n" + command }

    public var downloadsLine: String? { downloads.map { "Downloads from: " + $0 } }

    public var siteLine: String? { site.map { "Vendor site: " + $0 } }

    /// `<cli> install --watchdog`: the LaunchAgents of the agent and the watchdog, and the hooks.
    public static func installLaunchAgents(cli: String) -> CommandConfirm {
        CommandConfirm(
            title: "Install the LaunchAgents?",
            intro: "This writes the Claude Code hooks and the LaunchAgents of the agent and the "
                + "watchdog, then loads them:",
            command: ([cli] + WmCommand.install(watchdog: true).argv).joined(separator: " "),
            confirm: "Install"
        )
    }
}
