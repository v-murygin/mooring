import AppKit
import SwiftUI
import WMKit

/// The menu bar window: what needs the owner, the machine with the agent's controls beside it,
/// sessions, accounts, keep awake and remote access, and Open Panel last. Everything larger is
/// in Settings.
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
        let runState = AgentActions.runState(wm: status.wm, watchdog: status.watchdog, now: now)

        VStack(spacing: 0) {
            MenuBannerItems(banners: banners.filter { !$0.isUpdate })
            header(state: state, agent: agent, now: now, runState: runState, banners: banners)

            if let agent {
                if agent.sessionsLive > 0 {
                    MenuSeparator()
                    MenuSessions(agent: agent, now: now)
                }
                if let accounts = agent.accounts,
                   let plan = MenuAccountsPlan.make(
                       accounts: accounts, shown: preferences.menuShowsAccounts,
                       canSwitch: commands.canSwitchAccounts, now: now
                   )
                {
                    MenuSeparator()
                    MenuAccounts(plan: plan)
                }
                if let keepAwake = agent.keepAwake {
                    MenuSeparator()
                    MenuStateRow(title: "Keep Awake", value: MenuHeader.keepAwake(keepAwake)) {
                        commands.showSettings(.power)
                    }
                    MenuLid()
                }
            }

            let updates = banners.filter(\.isUpdate)
            if !updates.isEmpty {
                MenuSeparator()
                MenuBannerItems(banners: updates, separated: false)
            }
            MenuSeparator()
            Button {
                MenuWindow.close()
                commands.openPanel()
            } label: {
                HStack {
                    Text("Open Panel")
                    Spacer()
                    Text("⌘O").foregroundStyle(.tertiary)
                }
            }
            .buttonStyle(MenuRowStyle())
            .keyboardShortcut("o")
        }
        .padding(MenuLayout.outerPadding)
        .frame(width: MenuLayout.width)
        .background(MenuWindow.Reader())
        .onAppear { status.menuOpen = true; commands.menuOpened() }
        .onDisappear { status.menuOpen = false }
    }

    private func header(
        state: MenuState, agent: AgentStatus?, now: Date, runState: AgentRunState, banners: [MenuBanner]
    ) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 8) {
                Circle()
                    .fill(Self.dotColor(state))
                    .frame(width: 8, height: 8)
                VStack(alignment: .leading, spacing: 1) {
                    Text(MenuHeader.title(agent: status.agent))
                        .font(.headline)
                    Text(switcher.headerLine ?? MenuHeader.subtitle(
                        state: state, agent: agent, ctl: status.ctlRunning, now: now, runState: runState
                    ))
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
                }
                Spacer(minLength: 4)
                MenuControls(banners: banners)
            }
            if let failure = commands.recentFailure {
                Text(failure).font(.caption).foregroundStyle(.orange)
            }
            if let agent, let panel = MenuHeader.panelProblem(agent.panel, now: now) {
                Text(panel).font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 6)
    }

    /// The header's dot: green online, orange when a session waits, red for a problem, grey
    /// stopped or offline. The subtitle says the same in words.
    private static func dotColor(_ state: MenuState) -> Color {
        switch state {
        case .active, .idle: .green
        case .waiting: .orange
        case .problem: .red
        case .stopped, .disconnected: .gray
        }
    }
}

/// A row with a title, its state on the right and a chevron: it opens the Settings pane behind it.
struct MenuStateRow: View {
    let title: String
    let value: String
    let action: () -> Void

    var body: some View {
        Button {
            MenuWindow.close()
            action()
        } label: {
            HStack(spacing: 6) {
                Text(title)
                Spacer(minLength: 8)
                Text(value)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.tail)
                Image(systemName: "chevron.right")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(.tertiary)
            }
        }
        .buttonStyle(MenuRowStyle())
    }
}
