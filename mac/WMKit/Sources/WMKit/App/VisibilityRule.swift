public enum VisibilityIcon: Sendable {
    case menuBar
    case dock
}

public enum BothOffChoice: Sendable {
    case hideBoth
    case cancel
}

/// When the app may end up with no icon, and how it comes back.
public enum VisibilityRule {
    public static let bothOffTitle = "Workflow Murygin will have no icon."
    public static let bothOffMessage =
        "To open it again, open it from Applications or Spotlight - it then opens Settings."
    public static let bothOffConfirm = "Hide both"
    public static let bothOffCancel = "Cancel"

    /// True when turning `icon` off would leave the app with neither icon.
    public static func asksBeforeTurningOff(
        _ icon: VisibilityIcon, showInMenuBar: Bool, showInDock: Bool
    ) -> Bool {
        switch icon {
        case .menuBar: showInMenuBar && !showInDock
        case .dock: showInDock && !showInMenuBar
        }
    }

    /// True when Cmd-dragging the menu bar item out leaves the app with no icon. The
    /// item is already gone by then, so the alert asks afterwards.
    public static func asksAfterDragOut(showInMenuBar: Bool, showInDock: Bool) -> Bool {
        asksBeforeTurningOff(.menuBar, showInMenuBar: showInMenuBar, showInDock: showInDock)
    }

    /// The menu bar toggle after the both-off alert: Cancel puts the item back.
    public static func showInMenuBar(after choice: BothOffChoice) -> Bool {
        choice == .cancel
    }

    /// The tab a launch opens: with no icon the owner has nothing else to click.
    public static func onLaunch(showInMenuBar: Bool, showInDock: Bool) -> SettingsTab? {
        showInMenuBar || showInDock ? nil : .general
    }

    /// Opening the app again while it runs always opens General, whatever the toggles say,
    /// because macOS can hide a menu bar item without the app knowing.
    public static func onReopen(showInMenuBar: Bool, showInDock: Bool) -> SettingsTab {
        .general
    }
}
