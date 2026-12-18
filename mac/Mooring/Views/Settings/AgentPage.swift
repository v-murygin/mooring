import SwiftUI
import WMKit

/// One agent's page in the Agents tab: its header with Install or Update and the switch, a
/// built-in agent's accounts, and About. The tab owns the confirm, the switch and the custom agent's sheet and alert.
struct AgentPage: View {
    let agent: String
    let problem: String?
    let toggle: AnyView?
    let editable: Bool
    let press: (ToolRow, ToolAction) -> Void
    let edit: (CustomAgent) -> Void
    let remove: (CustomAgent) -> Void
    let back: () -> Void

    @Environment(ToolsStore.self) private var tools
    @Environment(ConfigStore.self) private var config

    var body: some View {
        Form {
            Section {
                header
            } header: {
                Button(action: back) {
                    Label("Agents", systemImage: "chevron.backward")
                }
                .buttonStyle(.borderless)
                .keyboardShortcut("[", modifiers: .command)
            }
            if let problem {
                Section {
                    Label(problem, systemImage: "exclamationmark.triangle")
                        .foregroundStyle(.secondary)
                        .textSelection(.enabled)
                }
            }
            if AgentRoute.showsAccounts(tool: tool) {
                AgentAccountsSection(agent: agent, press: press)
            }
            about
        }
        .formStyle(.grouped)
        .settingsPane()
    }

    private var tool: ToolRow? {
        tools.report?.tools.first { $0.id == agent && $0.group == "agent" }
    }

    private var custom: CustomAgent? {
        config.config?.config.customAgents.first { $0.name == agent }
    }

    @ViewBuilder
    private var header: some View {
        if let tool {
            ToolRowView(
                tool: tool, copied: .constant(nil), press: press, copy: { _, _ in }, accessory: toggle,
                isPageHeader: true
            )
        } else if let custom {
            HStack(spacing: 10) {
                ToolStatusIcon(status: .found)
                Text(custom.shownName)
                Spacer(minLength: 12)
                toggle
            }
        } else {
            Text(tools.problem ?? "Looking for the agents…")
                .foregroundStyle(.secondary)
        }
    }

    @ViewBuilder
    private var about: some View {
        if let path = tool?.path {
            Section("About") {
                LabeledContent("Path") {
                    Text(path)
                        .lineLimit(1)
                        .truncationMode(.middle)
                        .textSelection(.enabled)
                        .help(path)
                }
            }
        } else if let custom {
            let command = CustomAgentEdit.commandLine(custom)
            Section("About") {
                LabeledContent("Command") {
                    Text(command)
                        .font(.callout.monospaced())
                        .lineLimit(1)
                        .truncationMode(.middle)
                        .textSelection(.enabled)
                        .help(command)
                }
                HStack {
                    Spacer()
                    Button("Edit…") { edit(custom) }
                    Button("Remove…", role: .destructive) { remove(custom) }
                }
                .disabled(!editable)
            }
        }
    }
}
