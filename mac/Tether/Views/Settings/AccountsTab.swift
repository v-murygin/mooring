import AppKit
import SwiftUI
import WMKit

struct AccountsTab: View {
    @Environment(StatusStore.self) private var status
    @Environment(ActionRunner.self) private var runner
    @Environment(ToolsStore.self) private var tools
    @Environment(Preferences.self) private var preferences
    @Environment(MenuCommands.self) private var commands
    @Environment(AccountSwitcher.self) private var switcher

    var body: some View {
        Form {
            menu
            accounts
            details
            access
            switching
            if showsCodex {
                CodexHomesSection()
            }
            ForEach(otherGroups, id: \.agent) { group in
                otherGroup(group)
            }
        }
        .formStyle(.grouped)
        .settingsPane()
    }

    // MARK: Menu

    private var menu: some View {
        Section {
            Toggle("Show accounts in the menu", isOn: Binding(
                get: { preferences.menuShowsAccounts },
                set: { preferences.menuShowsAccounts = $0 }
            ))
            .controlSize(.mini)
        } footer: {
            Text(AccountSwitchText.menuFootnote(canSwitch: canSwitch))
                .font(.callout)
                .foregroundStyle(.secondary)
        }
    }

    // MARK: Accounts

    private var accounts: some View {
        Section {
            let rows = status.accountGroups.first { $0.agent == AccountsDisplay.claude }?.rows ?? []
            if rows.isEmpty {
                Text(status.agent?.cswap == nil
                    ? "The agent has not read the accounts yet."
                    : "cswap has no accounts.")
                    .foregroundStyle(.secondary)
            }
            ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                accountRow(row)
            }
            switchStatus
        } header: {
            Text(AccountsDisplay.title(agent: AccountsDisplay.claude))
        } footer: {
            Text(status.accountsLastRead)
                .font(.callout)
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .trailing)
        }
    }

    private func accountRow(_ row: AccountRow) -> some View {
        AccountRowView(
            title: row.name, active: row.active, subtitle: row.email,
            lines: row.windows + [row.loginExpires].compactMap { $0 },
            fiveHour: row.fiveHourPct, sevenDay: row.sevenDayPct
        ) {
            if canSwitch, row.canSwitch {
                Button("Switch…") { commands.switchAccount(number: row.id, name: row.name) }
                    .disabled(commands.accountSwitchLocked)
                    .lockedHelp(runner.lockReason)
            }
        }
    }

    /// The accounts of an agent other than Claude and Codex: shown, not edited.
    private func otherGroup(_ group: (agent: String, title: String, rows: [AccountRow])) -> some View {
        Section(group.title) {
            ForEach(Array(group.rows.enumerated()), id: \.offset) { _, row in
                AccountRowView(
                    title: row.signedIn ? row.name : "Not signed in", active: row.active, subtitle: nil,
                    lines: row.windows, fiveHour: row.fiveHourPct, sevenDay: row.sevenDayPct
                ) {}
            }
        }
    }

    private var canSwitch: Bool { commands.canSwitchAccounts }

    /// Codex's folders show once the agent knows Codex, also before any folder is signed in.
    private var showsCodex: Bool {
        status.agent?.agents.contains { $0.agent == "codex" } == true
            || status.accountGroups.contains { $0.agent == "codex" }
    }

    private var otherGroups: [(agent: String, title: String, rows: [AccountRow])] {
        status.accountGroups.filter { $0.agent != AccountsDisplay.claude && $0.agent != "codex" }
    }

    /// Where a switch is on its way, or why the last one failed.
    @ViewBuilder
    private var switchStatus: some View {
        if let line = switcher.headerLine {
            HStack(spacing: 8) {
                ProgressView().controlSize(.small)
                Text(line)
            }
        } else if let failure = switcher.recentFailure {
            Label(failure, systemImage: "exclamationmark.triangle.fill")
                .foregroundStyle(.red)
                .textSelection(.enabled)
        }
    }

    private var details: some View {
        Section {
            if status.agent?.cswap?.autoRunning == true {
                LabeledContent("Auto-switch") {
                    Text("Running")
                }
            }
            LabeledContent("cswap version") {
                Text(status.agent?.cswapVersion ?? "Not known")
            }
        }
    }

    // MARK: Check cswap access

    private var access: some View {
        Section {
            LabeledContent {
                // An agent older or newer than the app takes no access check; a lock waits.
                let why = tools.refusal ?? tools.lock(by: runner)?.help
                Button("Check cswap Access", action: runCheck)
                    .disabled(why != nil)
                    .lockedHelp(why)
            } label: {
                Text("cswap access")
                Text("Reads the accounts from this app the way the agent does. "
                    + "macOS may ask for Keychain access.")
            }
            CswapCheckStatus()
        }
    }

    @ViewBuilder
    private var switching: some View {
        if AccountSwitchText.keepsPanelButton(canSwitch: canSwitch) {
            panelSwitching
        }
    }

    private var panelSwitching: some View {
        Section {
            LabeledContent {
                Button("Switch Accounts in the Panel") {
                    if let url = status.connectionDisplay.machineURL {
                        NSWorkspace.shared.open(url)
                    }
                }
                .disabled(status.connectionDisplay.machineURL == nil)
            } label: {
                Text("Switching")
                Text("The panel switches this Mac's account.")
            }
        }
    }

    private func runCheck() {
        guard !tools.locked(by: runner) else { return }
        Task { await tools.checkCswap() }
    }
}

/// One account: its rings, its name with Active beside the active one, a line under it, its
/// usage lines and the actions at the end.
struct AccountRowView<Trailing: View>: View {
    let title: String
    let active: Bool
    /// cswap's email, or a Codex folder.
    let subtitle: String?
    let lines: [String]
    let fiveHour: Double?
    let sevenDay: Double?
    @ViewBuilder let trailing: Trailing

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            // The menu's rings, drawn larger for a row of several lines.
            UsageRings(fiveHour: fiveHour, sevenDay: sevenDay)
                .scaleEffect(1.5, anchor: .topLeading)
                .frame(width: 51, height: 21, alignment: .topLeading)
                .padding(.top, 1)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 3) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(title)
                        .fontWeight(.semibold)
                    if active {
                        Label("Active", systemImage: "checkmark.circle.fill")
                            .font(.callout)
                            .foregroundStyle(.green)
                            .labelStyle(ActiveLabelStyle())
                    }
                }
                if let subtitle {
                    Text(subtitle)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                        .textSelection(.enabled)
                        .help(subtitle)
                }
                ForEach(lines, id: \.self) { line in
                    Text(line)
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
            }
            Spacer(minLength: 0)
            trailing
        }
        .padding(.vertical, 2)
        .accessibilityElement(children: .contain)
    }
}

/// "Active" with its symbol before it, both in the label's color.
private struct ActiveLabelStyle: LabelStyle {
    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: 3) {
            configuration.icon
                .imageScale(.small)
            configuration.title
        }
    }
}
