/// What a banner's menu item does.
public enum MenuBannerAction: Equatable, Sendable {
    /// Opens Settings at the tab, and starts the action there.
    case settings(SettingsTab, SettingsAction?)
    case ctl(CtlAction)
    /// Reads `wm status` again: launchd did not answer, so no Start or Restart is offered.
    case refresh
}

/// Something the owner should act on, at the top of the menu.
public struct MenuBanner: Equatable, Sendable {
    public let message: String
    /// The menu item's title: what choosing it does.
    public let button: String
    public let action: MenuBannerAction

    public init(message: String, button: String, action: MenuBannerAction) {
        self.message = message
        self.button = button
        self.action = action
    }
}

public enum MenuBanners {
    /// Every banner that applies, highest first. `version` is this app's version.
    public static func evaluate(
        state: MenuState,
        wm: WmStatus?,
        agent: AgentStatus?,
        availability: WmAvailability,
        version: SemVer,
        setup: [SetupStepState],
        doctorErrors: Int
    ) -> [MenuBanner] {
        var banners: [MenuBanner] = []
        let launchdAnswered = AgentActions.runState(wm?.jobs.agent) != .unknown
        if let step = setup.first(where: { $0.status == .next && $0.step != .done })?.step {
            banners.append(MenuBanner(
                message: "Set up this Mac - \(step.title)", button: "Set Up This Mac…",
                action: .settings(.general, nil)
            ))
        }
        if let fuse = wm?.fuse, fuse.tripped {
            let note = fuse.note?.split(separator: "\n").first.map { " - \($0)" } ?? ""
            let message = "The agent stopped itself after repeated crashes" + note
            banners.append(launchdAnswered
                ? MenuBanner(message: message, button: "Clear and Start", action: .ctl(.start))
                : MenuBanner(message: message, button: MenuAgentItems.tryAgain, action: .refresh))
        }
        if state == .problem(.agentNotRunning) {
            let message = "The agent is not running"
            switch AgentActions.runState(wm?.jobs.agent) {
            case .on:
                banners.append(MenuBanner(message: message, button: "Restart Agent", action: .ctl(.restart)))
            case .off:
                banners.append(MenuBanner(message: message, button: "Start Agent", action: .ctl(.start)))
            case .unknown:
                banners.append(MenuBanner(message: message, button: MenuAgentItems.tryAgain, action: .refresh))
            }
        }
        if agent?.core.isRefused == true, wm?.paired != false {
            banners.append(MenuBanner(
                message: "The server refused this Mac's token", button: "Pair Again…",
                action: .settings(.connection, .pairAgain)
            ))
        }
        if let banner = versionBanner(wm: wm, agent: agent, availability: availability, app: version) {
            banners.append(banner)
        }
        if doctorErrors > 0 {
            banners.append(MenuBanner(
                message: doctorErrors == 1 ? "1 problem found" : "\(doctorErrors) problems found",
                button: "Show Problems", action: .settings(.diagnostics, nil)
            ))
        }
        return banners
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
            return MenuBanner(
                message: message, button: "Update Agent…", action: .settings(.agent, .updateAgent)
            )
        case .appOlder, .newerContract:
            return MenuBanner(message: message, button: "How to Update", action: .settings(.general, nil))
        }
    }
}
