import SwiftUI
import WMKit

/// One agent of the Agents list on one line. A click opens the agent's page, except on the
/// switch, which keeps its own hit area beside the button.
struct AgentListRowView<Switch: View>: View {
    let row: AgentListRow
    /// The status symbol, or nil while one of the agent's tool runs goes.
    let status: ToolStatus?
    /// The custom agent's command line, in place of a version.
    let commandLine: String?
    let open: () -> Void
    @ViewBuilder let toggle: Switch

    var body: some View {
        HStack(spacing: 10) {
            Button(action: open) {
                HStack(spacing: 10) {
                    leading
                    Text(row.name)
                    if let state {
                        Text(state)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                    Spacer(minLength: 12)
                    if let account = row.account {
                        Text(account.name)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                            .frame(maxWidth: 160, alignment: .trailing)
                        UsageRings(fiveHour: account.fiveHourPct, sevenDay: account.sevenDayPct)
                            .accessibilityLabel(account.ringDescription)
                    }
                }
                .contentShape(.rect)
            }
            .buttonStyle(.plain)
            .accessibilityHint("Opens its page")
            toggle
            Button(action: open) {
                Image(systemName: "chevron.forward")
                    .foregroundStyle(.tertiary)
                    .contentShape(.rect)
            }
            .buttonStyle(.plain)
            .accessibilityHidden(true)
        }
    }

    @ViewBuilder
    private var leading: some View {
        if let status {
            ToolStatusIcon(status: status)
        } else {
            ProgressView()
                .controlSize(.small)
                .frame(width: 22)
        }
    }

    private var state: String? {
        if let commandLine { return commandLine }
        switch row.state {
        case .notInstalled: return "Not installed"
        case .notSignedIn: return "Not signed in"
        case .update(let version): return "Update to \(version)"
        case .version(let version): return version
        }
    }
}
