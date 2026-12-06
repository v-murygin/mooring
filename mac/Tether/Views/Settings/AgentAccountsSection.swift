import AppKit
import SwiftUI
import WMKit

/// The accounts on a built-in agent's page: Claude's with the cswap group under them, Codex's
/// folders, or the one account another agent reports.
struct AgentAccountsSection: View {
    let agent: String
    let press: (ToolRow, ToolAction) -> Void

    var body: some View {
        switch agent {
        case AccountsDisplay.claude:
            ClaudeAccountsSection(press: press)
        case "codex":
            CodexHomesSection()
        default:
            OtherAccountsSection(agent: agent)
        }
    }
}

/// Claude's accounts: cswap's when it has any, else the one Claude reports.
private struct ClaudeAccountsSection: View {
    let press: (ToolRow, ToolAction) -> Void

    @Environment(StatusStore.self) private var status
    @Environment(ToolsStore.self) private var tools
    @Environment(ActionRunner.self) private var runner
    @Environment(MenuCommands.self) private var commands
    @Environment(AccountSwitcher.self) private var switcher
    @State private var problem: String?

    var body: some View {
        Section("Accounts") {
            switch status.pageAccounts(agent: AccountsDisplay.claude) {
            case .rows(let rows):
                ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                    accountRow(row)
                }
            case .tooOld(let line):
                AccountsNote(line: line)
            case .notRead:
                AccountsNote(line: AccountsNote.notRead)
            }
            if !hasCswap {
                Text("cswap adds more accounts.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
            switchStatus
            SignInProblem(problem: problem)
            if hasCswap, AccountSwitchText.keepsPanelButton(canSwitch: commands.canSwitchAccounts) {
                panelSwitching
            }
        }
        CswapGroup(press: press, installed: hasCswap)
    }

    private var hasCswap: Bool {
        tools.report?.tools.first { $0.id == "cswap" }?.found ?? (status.agent?.cswapVersion != nil)
    }

    private func accountRow(_ row: AccountRow) -> some View {
        AccountRowView(
            title: row.signedIn ? row.name : "Not signed in", active: row.active, subtitle: row.email,
            lines: row.windows + [row.loginExpires].compactMap { $0 },
            fiveHour: row.fiveHourPct, sevenDay: row.sevenDayPct
        ) {
            AccountRowActions(signedIn: row.signedIn && !loginExpired(row)) {
                problem = commands.openSignInInTerminal(agent: AccountsDisplay.claude, id: row.id)
            } buttons: {
                if commands.canSwitchAccounts, row.canSwitch {
                    Button("Switch…") { commands.switchAccount(number: row.id, name: row.name) }
                        .disabled(commands.accountSwitchLocked)
                        .lockedHelp(runner.lockReason)
                }
            }
        }
    }

    private func loginExpired(_ row: AccountRow) -> Bool {
        guard let expires = status.agent?.cswap?.accounts.first(where: { $0.number == row.id })?.loginExpiresAt
        else { return false }
        return expires <= status.now()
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

    private var panelSwitching: some View {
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

/// cswap under Claude's accounts: its tool row with Install, Update and Check cswap Access, the
/// Auto-switch line and the check's result.
private struct CswapGroup: View {
    let press: (ToolRow, ToolAction) -> Void
    let installed: Bool

    @Environment(StatusStore.self) private var status
    @Environment(ToolsStore.self) private var tools

    var body: some View {
        Section {
            if let tool = tools.report?.tools.first(where: { $0.id == "cswap" }) {
                ToolRowView(
                    tool: tool, copied: .constant(nil), press: press, copy: { _, _ in }, isPageHeader: true
                )
            } else if let version = status.agent?.cswapVersion {
                LabeledContent("cswap", value: version)
            }
            if installed {
                if status.agent?.cswap?.autoRunning == true {
                    Text("Auto-switch: on")
                }
            } else {
                Text("Several Claude accounts: cswap keeps them and switches between them")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
            CswapCheckStatus()
        } header: {
            Text("cswap")
        } footer: {
            if installed {
                Text(status.accountsLastRead)
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .trailing)
            }
        }
    }
}

/// The one account an agent other than Claude and Codex reports: shown, with Sign In.
private struct OtherAccountsSection: View {
    let agent: String

    @Environment(StatusStore.self) private var status
    @Environment(MenuCommands.self) private var commands
    @State private var problem: String?

    var body: some View {
        Section("Accounts") {
            switch status.pageAccounts(agent: agent) {
            case .rows(let rows):
                ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                    AccountRowView(
                        title: row.signedIn ? row.name : "Not signed in", active: row.active, subtitle: nil,
                        lines: row.windows, fiveHour: row.fiveHourPct, sevenDay: row.sevenDayPct
                    ) {
                        AccountRowActions(signedIn: row.signedIn) {
                            problem = commands.openSignInInTerminal(agent: agent, id: row.id)
                        }
                    }
                }
                SignInProblem(problem: problem)
            case .tooOld(let line):
                AccountsNote(line: line)
            case .notRead:
                AccountsNote(line: AccountsNote.notRead)
            }
        }
    }
}

/// A line in place of the accounts: not read yet, or the agent is too old to report them.
private struct AccountsNote: View {
    static let notRead = "The agent has not read the accounts yet."
    let line: String

    var body: some View {
        Text(line)
            .foregroundStyle(.secondary)
    }
}

/// An account's actions: Sign In as a button while it is not signed in, else in the row's
/// More menu with the other menu items.
struct AccountRowActions<Buttons: View, MenuItems: View>: View {
    let signedIn: Bool
    /// Codex's rows keep the menu for Make Default and Remove also before a sign-in.
    var alwaysShowsMenu = false
    let signIn: () -> Void
    @ViewBuilder var buttons: Buttons
    @ViewBuilder var menuItems: MenuItems

    var body: some View {
        HStack(spacing: 6) {
            buttons
            if !signedIn {
                Button("Sign In…", action: signIn)
                    .help("Opens Terminal to sign in to this account")
            }
            if signedIn || alwaysShowsMenu {
                Menu {
                    if signedIn {
                        Button("Sign In…", action: signIn)
                    }
                    menuItems
                } label: {
                    Label("More", systemImage: "ellipsis.circle")
                        .labelStyle(.iconOnly)
                }
                .menuStyle(.button)
                .buttonStyle(.borderless)
                .menuIndicator(.hidden)
                .fixedSize()
                .help("More")
            }
        }
    }
}

extension AccountRowActions where MenuItems == EmptyView {
    init(signedIn: Bool, signIn: @escaping () -> Void, @ViewBuilder buttons: () -> Buttons) {
        self.init(signedIn: signedIn, signIn: signIn, buttons: buttons, menuItems: { EmptyView() })
    }
}

extension AccountRowActions where Buttons == EmptyView, MenuItems == EmptyView {
    init(signedIn: Bool, signIn: @escaping () -> Void) {
        self.init(signedIn: signedIn, signIn: signIn, buttons: { EmptyView() }, menuItems: { EmptyView() })
    }
}

/// Why the last Sign In could not open Terminal.
private struct SignInProblem: View {
    let problem: String?

    var body: some View {
        if let problem {
            Label(problem, systemImage: "xmark.octagon.fill")
                .symbolRenderingMode(.multicolor)
                .font(.callout)
                .textSelection(.enabled)
        }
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
