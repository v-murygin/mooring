import Foundation

/// What a banner's menu item does.
public enum MenuBannerAction: Equatable, Sendable {
    /// Opens Settings at the tab, and starts the action there.
    case settings(SettingsTab, SettingsAction?)
    case ctl(CtlAction)
    /// Reads `wm status` again: launchd did not answer, so no Start or Restart is offered.
    case refresh
    /// System Settings > General > Login Items & Extensions.
    case openLoginItems
}

/// Something the owner should act on, at the top of the menu.
public struct MenuBanner: Equatable, Sendable {
    public let message: String
    /// The menu item's title: what choosing it does; nil when the app has nothing to offer.
    public let button: String?
    public let action: MenuBannerAction?
    /// An update on offer or a version mismatch: news, which the menu shows last.
    public let isUpdate: Bool

    public init(message: String, button: String, action: MenuBannerAction, isUpdate: Bool = false) {
        self.message = message
        self.button = button
        self.action = action
        self.isUpdate = isUpdate
    }

    /// A line the owner acts on elsewhere.
    public init(message: String, isUpdate: Bool = false) {
        self.message = message
        self.button = nil
        self.action = nil
        self.isUpdate = isUpdate
    }
}

public enum MenuBanners {
    /// Every banner that applies, highest first. `version` is this app's version, `appUpdate` a
    /// newer release of the app on offer.
    public static func evaluate(
        state: MenuState,
        wm: WmStatus?,
        agent: AgentStatus?,
        watchdog: WatchdogStatus?,
        availability: WmAvailability,
        version: SemVer,
        setup: [SetupStepState],
        doctorErrors: Int,
        launcher: LauncherOffer = .notOffered,
        loginItemsBlocked: Bool = false,
        now: Date,
        appUpdate: SemVer? = nil
    ) -> [MenuBanner] {
        var banners: [MenuBanner] = []
        let run = AgentActions.runState(wm: wm, watchdog: watchdog, now: now)
        // "Set up this Mac - <step>": the item says the first half, its subtitle the step.
        if let step = setup.first(where: { $0.status == .next && $0.step != .done })?.step {
            banners.append(MenuBanner(
                message: step.title, button: "Set Up This Mac…", action: .settings(.general, nil)
            ))
        }
        // First among the agent's problems: it is why the agent does not run.
        if loginItemsBlocked {
            banners.append(MenuBanner(
                message: "macOS blocks Mooring's background items", button: LoginItemsText.openLoginItems, action: .openLoginItems
            ))
        }
        if let fuse = wm?.fuse, fuse.tripped {
            let note = fuse.note?.split(separator: "\n").first.map { " - \($0)" } ?? ""
            let message = "Agent stopped after crashes" + note
            banners.append(run != .unknown
                ? MenuBanner(message: message, button: "Clear and Start", action: .ctl(.start))
                : MenuBanner(message: message, button: MenuAgentItems.tryAgain, action: .refresh))
        }
        // While Login Items blocks Mooring its banner says why, and Start could not run anyway.
        if state == .problem(.agentNotRunning), !loginItemsBlocked {
            let message = "Agent not running"
            // A restart asks first while sessions run, so its item ends in an ellipsis then.
            let asks = AgentActions.restart(agent: agent) != .run(.restart)
            let (button, action): (String, MenuBannerAction) = switch run {
            case .on: (asks ? "Restart Agent…" : "Restart Agent", .ctl(.restart))
            case .off: ("Start Agent", .ctl(.start))
            case .unknown: (MenuAgentItems.tryAgain, .refresh)
            }
            banners.append(MenuBanner(
                message: run != .unknown ? message
                    : wm == nil ? MenuAgentItems.notReadLine : MenuAgentItems.unknownLine,
                button: button, action: action
            ))
        }
        if agent?.core.isRefused == true, wm?.paired != false {
            banners.append(MenuBanner(
                message: "Server refused this Mac's token", button: "Pair Again…",
                action: .settings(.connection, .pairAgain)
            ))
        }
        if let banner = versionBanner(wm: wm, agent: agent, availability: availability, app: version) {
            // An update reloads the jobs behind the owner's Login Items switch: the line stays, the item goes.
            banners.append(loginItemsBlocked && banner.action == .settings(.agent, .updateAgent)
                ? MenuBanner(message: banner.message, isUpdate: true) : banner)
        }
        if let appUpdate {
            banners.append(MenuBanner(
                message: "Mooring \(appUpdate) is available", button: "Update Mooring",
                action: .settings(.general, .updateApp), isUpdate: true
            ))
        }
        if doctorErrors > 0 {
            banners.append(MenuBanner(
                message: doctorErrors == 1 ? "1 problem found" : "\(doctorErrors) problems found",
                button: "Show Problems", action: .settings(.diagnostics, nil)
            ))
        }
        // An offer, not a problem: last, and not while the switch it needs is blocked.
        if !loginItemsBlocked, let banner = launcherBanner(launcher) {
            banners.append(banner)
        }
        return banners
    }

    private static func launcherBanner(_ offer: LauncherOffer) -> MenuBanner? {
        let row = LoginItemsRow.make(offer)
        switch offer {
        case .switchToLauncher, .useThisCopy:
            guard let row, let button = row.button else { return nil }
            return MenuBanner(message: row.text, button: button.title, action: .settings(.agent, .loginItems))
        case .notOffered, .moveToApplications, .agentTooOld, .active:
            return nil
        }
    }

    private static func versionBanner(
        wm: WmStatus?, agent: AgentStatus?, availability: WmAvailability, app: SemVer
    ) -> MenuBanner? {
        let verdict = VersionCheck.verdict(app: app, agent: agent, wm: wm, availability: availability)
        let message = verdict.message(
            app: app,
            running: agent.flatMap { SemVer($0.agentVersion) },
            onDisk: wm.flatMap { SemVer($0.wmVersion) }
        )
        guard let message else { return nil }
        switch verdict {
        case .same:
            return nil
        case .agentOlder:
            return verdict.updateAgentTitle.map {
                MenuBanner(message: message, button: $0, action: .settings(.agent, .updateAgent), isUpdate: true)
            } ?? MenuBanner(message: message, isUpdate: true)
        case .appOlder, .newerContract:
            return MenuBanner(
                message: message, button: "How to Update", action: .settings(.general, nil), isUpdate: true
            )
        }
    }
}
