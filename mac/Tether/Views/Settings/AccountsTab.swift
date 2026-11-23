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
            Text("Accounts stay here; you can switch them here or in the panel.")
                .font(.callout)
                .foregroundStyle(.secondary)
        }
    }

    // MARK: Accounts

    private var accounts: some View {
        Section {
            let rows = status.accountRows
            if rows.isEmpty {
                Text(status.agent?.accounts == nil
                    ? "The agent has not read the accounts yet."
                    : "cswap has no accounts.")
                    .foregroundStyle(.secondary)
            }
            ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                accountRow(row)
            }
            switchStatus
        } header: {
            Text("Accounts")
        } footer: {
            Text(status.accountsLastRead)
                .font(.callout)
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .trailing)
        }
    }

    private func accountRow(_ row: AccountRow) -> some View {
        HStack(alignment: .top, spacing: 12) {
            // The menu's rings, drawn larger for a row of several lines.
            UsageRings(fiveHour: row.fiveHourPct, sevenDay: row.sevenDayPct)
                .scaleEffect(1.5, anchor: .topLeading)
                .frame(width: 51, height: 21, alignment: .topLeading)
                .padding(.top, 1)
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(row.ringDescription)
            VStack(alignment: .leading, spacing: 3) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(row.name)
                        .fontWeight(.semibold)
                    if row.active {
                        Label("Active", systemImage: "checkmark.circle.fill")
                            .font(.callout)
                            .foregroundStyle(.green)
                            .labelStyle(ActiveLabelStyle())
                    }
                }
                if let email = row.email {
                    Text(email)
                        .foregroundStyle(.secondary)
                        .textSelection(.enabled)
                }
                ForEach(row.windows + [row.loginExpires].compactMap { $0 }, id: \.self) { line in
                    Text(line)
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
            }
            Spacer(minLength: 0)
            if canSwitch, !row.active, let number = row.number {
                Button("Switch…") { commands.switchAccount(number: number, name: row.name) }
                    .disabled(commands.confirming || switcher.switching != nil)
            }
        }
        .padding(.vertical, 2)
        .accessibilityElement(children: .contain)
    }

    private var canSwitch: Bool { commands.canSwitchAccounts }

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
            if status.agent?.accounts?.autoRunning == true {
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
