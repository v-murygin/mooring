import AppKit
import SwiftUI
import WMKit

/// Every coding agent Tether can run on this Mac. The built-in ones come from `wm tools` with
/// their Install, Update and Sign In buttons; each but Claude has an on/off switch, written to
/// `disabled_agents`. The owner's ACP agents (`custom_agents`) are added, edited and removed here.
struct AgentsTab: View {
    @Environment(StatusStore.self) private var status
    @Environment(ToolsStore.self) private var tools
    @Environment(ConfigStore.self) private var config
    @Environment(ActionRunner.self) private var runner
    @Environment(MenuCommands.self) private var menu

    @State private var pendingRun: ConfirmedRun?
    @State private var copied: String?
    /// Why the last switch, edit or Terminal run failed.
    @State private var problem: String?
    @State private var editing: SheetTarget?
    @State private var removing: CustomAgent?
    @State private var restartAsk: AgentConfirm?

    var body: some View {
        Form {
            if let problem {
                Section {
                    Label(problem, systemImage: "exclamationmark.triangle")
                        .foregroundStyle(.secondary)
                        .textSelection(.enabled)
                }
            }
            builtInSection
            customSection
        }
        .formStyle(.grouped)
        .settingsPane()
        .confirmsRun($pendingRun, onAlternate: openInTerminal) { run in
            if case .tool(let id, _) = run.key { tools.runStarting(tool: id) }
        }
        .sheet(item: $editing) { target in
            CustomAgentSheet(editing: target.agent, taken: takenNames(except: target.agent)) { agent in
                save(CustomAgentEdit.saving(agent, in: customAgents))
            }
        }
        .alert(
            "Remove \(removing?.shownName ?? "")?",
            isPresented: Binding(get: { removing != nil }, set: { if !$0 { removing = nil } }),
            presenting: removing
        ) { agent in
            Button("Remove", role: .destructive) {
                save(CustomAgentEdit.removing(agent.name, from: customAgents))
            }
            Button("Cancel", role: .cancel) {}
        } message: { agent in
            Text("Its ended sessions can no longer resume, and its schedules stop running. "
                + "The agent restarts to drop \(agent.shownName).")
        }
        .alert(
            restartAsk?.title ?? "",
            isPresented: Binding(get: { restartAsk != nil }, set: { if !$0 { restartAsk = nil } }),
            presenting: restartAsk
        ) { confirm in
            Button(confirm.button) { Task { await restart() } }
                .keyboardShortcut(.defaultAction)
            Button("Later", role: .cancel) {}
        } message: { confirm in
            Text(confirm.message)
        }
        .task { await config.load() }
        .task { await tools.refreshOnOpen() }
    }

    // MARK: Built-in agents

    private var builtInSection: some View {
        Section {
            if let report = tools.report {
                ForEach(report.tools.filter { $0.group == "agent" }, id: \.id) { tool in
                    ToolRowView(tool: tool, copied: $copied, press: press, copy: copy,
                                accessory: CustomAgentEdit.hasSwitch(agent: tool.id, found: tool.found)
                                    ? AnyView(toggle(tool.id, name: tool.name)) : nil)
                }
            } else {
                Text(tools.problem ?? "Looking for the agents…")
                    .foregroundStyle(.secondary)
            }
        } header: {
            Text("Agents")
        } footer: {
            footer("An agent that is off is not offered for new sessions on this Mac. "
                + "Its sessions keep running and can resume.")
        }
    }

    // MARK: Your agents

    private var customSection: some View {
        Section {
            ForEach(customAgents) { agent in
                customRow(agent)
            }
            ForEach(config.config?.config.skippedAgents ?? [], id: \.name) { skipped in
                Label("\(skipped.name) is not used: \(skipped.reason)", systemImage: "exclamationmark.triangle")
                    .foregroundStyle(.secondary)
            }
            HStack {
                Spacer()
                if config.saving == "custom_agents" || config.saving == "disabled_agents" {
                    ProgressView()
                        .controlSize(.small)
                }
                Button("Add Agent…") { editing = SheetTarget(agent: nil) }
                    .disabled(!editable)
            }
        } header: {
            Text("Your agents")
        } footer: {
            footer("Any agent that speaks ACP. Its command runs on this Mac only, "
                + "and it runs shell commands without asking, in every mode.")
        }
    }

    private func customRow(_ agent: CustomAgent) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text(agent.shownName)
                Text(CustomAgentEdit.commandLine(agent))
                    .font(.callout.monospaced())
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .help(CustomAgentEdit.commandLine(agent))
            }
            Spacer(minLength: 12)
            toggle(agent.name, name: agent.shownName)
            Menu {
                Button("Edit…") { editing = SheetTarget(agent: agent) }
                Button("Remove…", role: .destructive) { removing = agent }
            } label: {
                Label("More", systemImage: "ellipsis.circle")
                    .labelStyle(.iconOnly)
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .fixedSize()
            .disabled(!editable)
        }
        .contextMenu {
            Button("Edit…") { editing = SheetTarget(agent: agent) }
                .disabled(!editable)
            Button("Remove…", role: .destructive) { removing = agent }
                .disabled(!editable)
        }
    }

    private func toggle(_ agent: String, name: String) -> some View {
        Toggle(isOn: Binding(
            get: { !disabled.contains(agent) },
            set: { on in switchAgent(agent, on: on) }
        )) {
            Text("\(name) on this Mac")
        }
        .labelsHidden()
        .toggleStyle(.switch)
        .controlSize(.small)
        .disabled(!editable)
        .help(disabled.contains(agent) ? "Off: not offered for new sessions" : "On")
    }

    private func footer(_ text: String) -> some View {
        Text(text)
            .font(.callout)
            .foregroundStyle(.secondary)
            .frame(maxWidth: .infinity, alignment: .leading)
    }

    // MARK: State

    private var disabled: [String] { config.config?.config.disabledAgents ?? [] }
    private var customAgents: [CustomAgent] { config.config?.config.customAgents ?? [] }
    private var editable: Bool { config.config != nil && config.saving == nil }

    private func takenNames(except agent: CustomAgent?) -> [String] {
        customAgents.map(\.name).filter { $0 != agent?.name }
    }

    /// A refused write shows why; the switch reads the config again, so it shows what is set.
    private func switchAgent(_ agent: String, on: Bool) {
        guard editable else { return }
        problem = nil
        Task {
            if await config.setDisabledAgents(CustomAgentEdit.switched(disabled, agent: agent, on: on)) == nil {
                problem = config.problem
            }
        }
    }

    /// Writes the owner's agents, then restarts the agent so it uses them: at once, or after
    /// asking while a session runs.
    private func save(_ next: [CustomAgent]) {
        guard editable, next != customAgents else { return }
        problem = nil
        Task {
            guard await config.setCustomAgents(next) != nil else {
                problem = config.problem
                return
            }
            switch AgentActions.restart(agent: status.agent) {
            case .run: await restart()
            case .confirm(let confirm): restartAsk = confirm
            }
        }
    }

    private func restart() async {
        if let reason = runner.lockReason {
            problem = reason
            return
        }
        guard case .ok = await status.ctl(.restart).reply(CtlAnswer.self) else {
            problem = "The agent did not restart - restart it in Service to use the change"
            return
        }
    }

    // MARK: Tool buttons

    private func press(_ tool: ToolRow, _ action: ToolAction) {
        problem = nil
        switch tools.step(for: tool, action: action, runner: runner) {
        case .confirm(let request):
            pendingRun = ConfirmedRun(
                confirm: request.confirm, command: request.command, key: .tool(id: tool.id, action: action.id),
                title: request.title
            )
        case .copy(let text):
            copy(text, key: tool.id + action.id)
        case .check:
            Task { await tools.checkCswap() }
        case .refused:
            break
        }
    }

    private func copy(_ text: String, key: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        copied = key
        Task {
            try? await Task.sleep(for: .seconds(2))
            if copied == key { copied = nil }
        }
    }

    private func openInTerminal(_ run: ConfirmedRun) {
        guard case .tool(let id, let action) = run.key else { return }
        problem = menu.openToolInTerminal(tool: id, action: action)
        if problem == nil { tools.startFollowingTerminalRun() }
    }
}

/// What the sheet edits: a saved agent, or nil for a new one.
private struct SheetTarget: Identifiable {
    let agent: CustomAgent?
    var id: String { agent?.name ?? "" }
}
