import AppKit
import ServiceManagement
import SwiftUI
import UserNotifications
import WMKit

struct GeneralTab: View {
    @Environment(Preferences.self) private var preferences
    @Environment(SettingsRouter.self) private var router
    @Environment(StatusStore.self) private var status
    @Environment(ToolsStore.self) private var tools
    @Environment(ActionRunner.self) private var runner
    @Environment(LoginItem.self) private var loginItem

    @State private var pendingRun: ConfirmedRun?
    @State private var notifications: UNAuthorizationStatus?
    @State private var showsAppUpdate = false

    /// The owner may come back from System Settings with a login item or notifications changed.
    private let becameActive = NotificationCenter.default
        .publisher(for: NSApplication.didBecomeActiveNotification)

    static let appVersion = (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String)
        .flatMap(SemVer.init) ?? SemVer(0, 0, 0)

    var body: some View {
        Form {
            if SetupSteps.showsCard(steps) {
                setupCard
            }
            icons
            openAtLogin
            notices
            about
        }
        .formStyle(.grouped)
        .settingsPane()
        .confirmsRun($pendingRun)
        .onChange(of: SetupSteps.rescan(steps), initial: true) { _, rescan in
            tools.rescanWhileWaiting(rescan == .tools)
        }
        .onDisappear { tools.rescanWhileWaiting(false) }
        .task(id: SetupSteps.rescan(steps)) {
            guard SetupSteps.rescan(steps) == .status else { return }
            while !Task.isCancelled {
                try? await Task.sleep(for: RefreshCadence.toolsRescan)
                guard !Task.isCancelled else { return }
                await status.refresh()
            }
        }
        .task { await readSystemSettings() }
        .onReceive(becameActive) { _ in
            Task { await readSystemSettings() }
        }
    }

    // MARK: Setup

    private var steps: [SetupStepState] {
        SetupSteps.evaluate(tools: tools.report, availability: status.availability, wm: status.wm)
    }

    private var setupCard: some View {
        Section("Set up this Mac") {
            ForEach(steps, id: \.step) { state in
                HStack(alignment: .center, spacing: 10) {
                    HStack(spacing: 10) {
                        statusIcon(state.status)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(state.step.title)
                                .foregroundStyle(state.status == .unknown ? .secondary : .primary)
                            Text(detail(state))
                                .font(.callout)
                                .foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .accessibilityElement(children: .combine)
                    Spacer(minLength: 12)
                    if state.status == .next {
                        stepButton(state.step)
                    }
                }
            }
        }
    }

    private func statusIcon(_ status: SetupStatus) -> some View {
        let symbol = switch status {
        case .done: "checkmark.circle.fill"
        case .next: "arrow.right.circle.fill"
        case .missing: "circle"
        case .unknown: "circle.dashed"
        }
        let style = switch status {
        case .done: AnyShapeStyle(.green)
        case .next: AnyShapeStyle(.tint)
        case .missing, .unknown: AnyShapeStyle(.tertiary)
        }
        return Image(systemName: symbol)
            .font(.title3)
            .foregroundStyle(style)
            .frame(width: 22)
            .accessibilityLabel(statusLabel(status))
    }

    private func statusLabel(_ status: SetupStatus) -> String {
        switch status {
        case .done: "Done"
        case .next: "Next step"
        case .missing: "Missing"
        case .unknown: "Not checked yet"
        }
    }

    private func detail(_ state: SetupStepState) -> String {
        let notChecked = "Checked once the agent is installed"
        switch (state.step, state.status) {
        case (.tools, .done): return "Claude Code, tmux, uv and git found"
        case (.tools, .unknown): return notChecked
        case (.tools, _): return "Not found: " + missingTools.joined(separator: ", ")
        case (.agentInstalled, .done): return "wm found"
        case (.agentInstalled, .unknown): return "Looking for wm"
        case (.agentInstalled, _):
            return "Copy the install line from the panel's Add machine dialog"
        case (.paired, .done): return status.wm?.machineId.map { "Paired as machine \($0)" } ?? "Paired"
        case (.paired, .unknown): return notChecked
        case (.paired, _): return "Pair it with a code from the panel's Add machine dialog"
        case (.launchAgents, .done): return "The agent and the watchdog start at login"
        case (.launchAgents, .unknown): return notChecked
        case (.launchAgents, _): return "Starts the agent and the watchdog at login"
        case (.done, .done): return "This Mac is set up"
        case (.done, _): return "Finish the steps above"
        }
    }

    private var missingTools: [String] {
        tools.report?.tools.filter { $0.required && !$0.found }.map(\.name) ?? []
    }

    @ViewBuilder
    private func stepButton(_ step: SetupStep) -> some View {
        switch step {
        case .tools:
            Button("Open Tools") { router.open(.tools) }
        case .agentInstalled:
            Button("Open Panel") {
                NSWorkspace.shared.open(AppIdentity.builtInServer.appending(path: "machines"))
            }
        case .paired:
            Button("Pair...") { router.open(.connection, action: .pairAgain) }
        case .launchAgents:
            let install = Button("Install") {
                pendingRun = ConfirmedRun(
                    confirm: .installLaunchAgents,
                    command: .install(watchdog: true),
                    title: "Install the LaunchAgents"
                )
            }
            .disabled(runner.actionsLocked)
            if runner.actionsLocked {
                install.help(ActionRunner.busyMessage)
            } else {
                install
            }
        case .done:
            EmptyView()
        }
    }

    // MARK: Icons

    private var icons: some View {
        Section {
            Toggle(isOn: iconShown(.menuBar)) {
                Text("Show in menu bar")
                Text("If the icon does not show, check System Settings > Menu Bar.")
            }
            .controlSize(.mini)
            Toggle("Show in Dock", isOn: iconShown(.dock))
                .controlSize(.mini)
        }
    }

    /// Turning off the last icon asks first; the toggle stays on until the owner chooses.
    private func iconShown(_ icon: VisibilityIcon) -> Binding<Bool> {
        let preferences = preferences
        return Binding(
            get: { icon == .menuBar ? preferences.showInMenuBar : preferences.showInDock },
            set: { shown in
                let asks = !shown && VisibilityRule.asksBeforeTurningOff(
                    icon, showInMenuBar: preferences.showInMenuBar, showInDock: preferences.showInDock
                )
                guard asks else {
                    Self.set(icon, shown, preferences)
                    return
                }
                DispatchQueue.main.async {
                    if BothOffAlert.run() == .hideBoth {
                        Self.set(icon, false, preferences)
                    }
                }
            }
        )
    }

    private static func set(_ icon: VisibilityIcon, _ shown: Bool, _ preferences: Preferences) {
        switch icon {
        case .menuBar: preferences.showInMenuBar = shown
        case .dock: preferences.showInDock = shown
        }
    }

    // MARK: Open at login

    private var openAtLogin: some View {
        Section {
            Toggle(isOn: Binding(get: { loginItem.isOn }, set: { loginItem.set($0) })) {
                Text("Open at login")
                Text("The agent starts at login on its own; this only opens the app.")
            }
            .controlSize(.mini)
            .disabled(!loginItem.canChange)
            LabeledContent("Status") {
                switch loginItem.status {
                case .enabled:
                    Text("Opens at login")
                case .requiresApproval:
                    HStack {
                        Text("Needs your approval")
                        Button("Open Login Items") { SMAppService.openSystemSettingsLoginItems() }
                    }
                default:
                    Text("Off")
                }
            }
            if let problem = loginItem.problem {
                Text(problem)
                    .font(.callout)
                    .foregroundStyle(.red)
            }
        }
    }

    // MARK: Notifications

    private var notices: some View {
        Section {
            Toggle("Notify me about agent problems", isOn: Binding(
                get: { preferences.notifyAgentHealth },
                set: { preferences.notifyAgentHealth = $0 }
            ))
            .controlSize(.mini)
            LabeledContent("Notifications") {
                switch notifications {
                case .authorized?, .provisional?, .ephemeral?:
                    Text("Allowed")
                case .denied?:
                    HStack {
                        Text("Turned off in System Settings")
                        Button("Open Notification Settings") { openNotificationSettings() }
                    }
                case .notDetermined?:
                    Text("Not asked yet")
                default:
                    Text("Checking")
                }
            }
        }
    }

    private func openNotificationSettings() {
        let id = Bundle.main.bundleIdentifier ?? AppIdentity.bundleID
        let settings = "x-apple.systempreferences:com.apple.Notifications-Settings.extension?id=\(id)"
        if let url = URL(string: settings) {
            NSWorkspace.shared.open(url)
        }
    }

    private func readSystemSettings() async {
        loginItem.refresh()
        notifications = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus
    }

    // MARK: About

    private var about: some View {
        let app = Self.appVersion
        let running = status.agent.flatMap { SemVer($0.agentVersion) }
        let onDisk = status.wm.flatMap { SemVer($0.wmVersion) }
        let verdict = VersionCheck.verdict(
            app: app, running: running, onDisk: onDisk, availability: status.availability
        )
        return Section("About") {
            Text(VersionCheck.aboutLine(
                app: app, running: status.agent?.agentVersion, onDisk: status.wm?.wmVersion,
                availability: status.availability
            ))
            .textSelection(.enabled)
            if let message = verdict.message(app: app, running: running, onDisk: onDisk) {
                HStack {
                    Label(message, systemImage: "exclamationmark.circle")
                        .foregroundStyle(.secondary)
                    Spacer()
                    if case .agentOlder = verdict {
                        Button("Update agent") { router.open(.agent, action: .updateAgent) }
                    }
                }
            }
            DisclosureGroup("How to update the app", isExpanded: $showsAppUpdate) {
                appUpdate(version: { if case .appOlder(let agent) = verdict { agent } else { nil } }())
            }
        }
    }

    private func appUpdate(version: SemVer?) -> some View {
        let lines = VersionCheck.appInstallLines(version: version)
        return VStack(alignment: .leading, spacing: 8) {
            Text("In Terminal, download the release, check it and open it:")
            Text(lines)
                .font(.callout.monospaced())
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(8)
                .background(Color(nsColor: .textBackgroundColor), in: .rect(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(.separator))
            HStack {
                Text("Then drag Workflow Murygin to Applications, replace the old copy and open it.")
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer()
                Button("Copy") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(lines, forType: .string)
                }
            }
        }
        .padding(.vertical, 4)
    }
}
