import SwiftUI
import WMKit

/// The menu bar item's native menu: what needs the owner, the agent's state, sessions,
/// accounts and keep-awake as information, then the actions. Everything larger is in Settings.
struct MenuContent: View {
    @Environment(StatusStore.self) private var status
    @Environment(ToolsStore.self) private var tools
    @Environment(DoctorStore.self) private var doctor
    @Environment(MenuCommands.self) private var commands
    @Environment(Preferences.self) private var preferences
    @Environment(AccountSwitcher.self) private var switcher
    @Environment(LauncherStore.self) private var launcher
    @Environment(AppUpdater.self) private var updater

    var body: some View {
        let state = status.menuState
        let now = status.now()
        // Sessions, the links and keep-awake come only from a file the running agent wrote.
        let agent = status.agentFile == .fresh ? status.agent : nil

        let banners = MenuBanners.evaluate(
            state: state, wm: status.wm, agent: status.agent, watchdog: status.watchdog,
            availability: status.availability,
            version: AppIdentity.version,
            setup: SetupSteps.evaluate(tools: tools.report, availability: status.availability, wm: status.wm),
            doctorErrors: doctor.errorCount,
            launcher: launcher.bannerOffer,
            loginItemsBlocked: launcher.blocked,
            now: now,
            appUpdate: updater.availableVersion
        )
        MenuBannerItems(banners: banners)

        Section(MenuHeader.title(agent: status.agent)) {
            Text(switcher.headerLine ?? MenuHeader.line(
                state: state, agent: agent, ctl: status.ctlRunning, now: now,
                runState: AgentActions.runState(wm: status.wm, watchdog: status.watchdog, now: now)
            ))
            if let failure = commands.recentFailure {
                Text(failure)
            }
            if let agent {
                Text(MenuHeader.server(agent.core, now: now))
                Text(MenuHeader.panel(agent.panel, now: now))
            }
        }

        if let agent {
            MenuSessions(agent: agent, now: now)
            if let accounts = agent.accounts,
               let plan = MenuAccountsPlan.make(
                   accounts: accounts, shown: preferences.menuShowsAccounts,
                   canSwitch: commands.canSwitchAccounts, now: now
               )
            {
                MenuAccounts(plan: plan)
            }
            if let keepAwake = agent.keepAwake {
                Divider()
                Text(MenuHeader.keepAwake(keepAwake))
            }
        }

        MenuLid()

        MenuActions(banners: banners)
    }
}
