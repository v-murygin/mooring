/// What the wm on disk can do beyond 0.5.0, read from `wm status`'s `commands`; a feature is on
/// only when its entry is listed.
public struct Capabilities: Sendable, Equatable {
    /// `wm install --launcher`.
    public let launcher: Bool
    /// `wm tools latest` and the update verdicts.
    public let toolUpdates: Bool
    /// `wm accounts switch`.
    public let accountSwitch: Bool
    /// `wm machine rename`.
    public let rename: Bool
    /// `wm join`.
    public let join: Bool

    public init(launcher: Bool, toolUpdates: Bool, accountSwitch: Bool, rename: Bool, join: Bool) {
        self.launcher = launcher
        self.toolUpdates = toolUpdates
        self.accountSwitch = accountSwitch
        self.rename = rename
        self.join = join
    }

    /// Every feature off without a status.
    public static func from(_ wm: WmStatus?) -> Capabilities {
        let listed = Set(wm?.commands ?? [])
        return Capabilities(
            launcher: listed.contains("install --launcher"),
            toolUpdates: listed.contains("tools latest"),
            accountSwitch: listed.contains("accounts switch"),
            rename: listed.contains("machine rename"),
            join: listed.contains("join")
        )
    }
}
