import SwiftUI
import WMKit

/// Every coding agent Mooring can run on this Mac, one line each; a line opens the agent's page.
/// The built-in ones come from `wm tools`; each but Claude has an on/off switch, written to
/// `disabled_agents`. The owner's ACP agents (`custom_agents`) are added, edited and removed here.
struct AgentsTab: View {
    @Environment(SettingsRouter.self) private var router
    @Environment(StatusStore.self) private var status
    @Environment(ToolsStore.self) private var tools
    @Environment(ConfigStore.self) private var config
    @Environment(ActionRunner.self) private var runner
    @Environment(MenuCommands.self) private var menu

    @State private var path: [String] = []
    @State private var pendingRun: ConfirmedRun?
    /// Why the last switch, edit or Terminal run failed.
    @State private var problem: String?
    @State private var editing: SheetTarget?
    @State private var removing: CustomAgent?
    @State private var restartAsk: AgentConfirm?
    @State private var route = AgentRoute()

    var body: some View {
        NavigationStack(path: $path) {
            list
                .navigationDestination(for: String.self) { agent in
                    page(agent)
                        .navigationBarBackButtonHidden()
                }
        }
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
        .onChange(of: router.pendingAction, initial: true) { takeRoutedAction() }
        .onChange(of: tools.report) { takeRoutedAction() }
        .onChange(of: tools.locked(by: runner)) { takeRoutedAction() }
        .onChange(of: rows.map(\.id)) { _, ids in
            guard tools.report != nil, config.config != nil else { return }
            path.removeAll { !ids.contains($0) }
        }
    }

    private var list: some View {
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
    }

    private func page(_ agent: String) -> some View {
        let row = rows.first { $0.id == agent }
        return AgentPage(
            agent: agent, problem: problem,
            toggle: row.flatMap { $0.hasSwitch ? AnyView(toggle($0.id, name: $0.name)) : nil },
            editable: editable, press: press,
            edit: { editing = SheetTarget(agent: $0) }, remove: { removing = $0 },
            back: { path.removeAll() }
        )
    }

    // MARK: Built-in agents

    private var builtInSection: some View {
        Section {
            if tools.report != nil {
                ForEach(rows.filter { !$0.isCustom }) { row in
                    listRow(row)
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
            ForEach(rows.filter(\.isCustom)) { row in
                listRow(row)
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

    private func listRow(_ row: AgentListRow) -> some View {
        let custom = customAgents.first { $0.name == row.id && row.isCustom }
        return AgentListRowView(
            row: row, status: symbol(of: row), commandLine: custom.map(CustomAgentEdit.commandLine),
            open: { path = [row.id] }
        ) {
            if row.hasSwitch { toggle(row.id, name: row.name) }
        }
        .contextMenu {
            if let custom {
                Button("Edit…") { editing = SheetTarget(agent: custom) }
                    .disabled(!editable)
                Button("Remove…", role: .destructive) { removing = custom }
                    .disabled(!editable)
            }
        }
    }

    /// Nil while one of the agent's tool runs goes.
    private func symbol(of row: AgentListRow) -> ToolStatus? {
        guard !row.isCustom, let tool = tools.report?.tools.first(where: { $0.id == row.id }) else { return .found }
        if tools.progress(for: tool.id, runner: runner)?.isRunning == true { return nil }
        return ToolRowDisplay.status(tool)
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
    private var rows: [AgentListRow] {
        AgentListRows.make(
            tools: tools.report?.tools ?? [], status: status.agent, now: status.now(), custom: customAgents,
            disabled: disabled
        )
    }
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
        case .check:
            Task { await tools.checkCswap() }
        case .copy, .refused:
            break
        }
    }

    private func openInTerminal(_ run: ConfirmedRun) {
        guard case .tool(let id, let action) = run.key else { return }
        problem = menu.openToolInTerminal(tool: id, action: action)
        if problem == nil { tools.startFollowingTerminalRun() }
    }

    // MARK: Routes

    /// A route from the menu or the doctor opens an agent's page once; a tool run there (cswap's
    /// on Claude Code's page) waits, as in Tools, while another action holds the agent.
    private func takeRoutedAction() {
        guard router.tab == .agents, let pending = router.pendingAction else { return }
        if let agent = route.pageToOpen(for: pending) { show(agent) }
        switch pending {
        case .showAgent:
            take()
        case .checkCswap:
            guard !tools.locked(by: runner) else { return }
            take()
            if tools.refusal == nil { Task { await tools.checkCswap() } }
        case .runTool(let id, let action) where AgentRoute.page(for: pending) != nil:
            guard let report = tools.report, !tools.locked(by: runner) else { return }
            take()
            guard let tool = report.tools.first(where: { $0.id == id }),
                  let action = tool.actions.first(where: { $0.id == action })
            else { return }
            press(tool, action)
        default:
            return
        }
    }

    private func take() {
        _ = router.takeAction()
        route.taken()
    }

    /// An agent the rows do not have opens nothing once they are read; before, the page waits
    /// for them and closes if its agent is not there.
    private func show(_ agent: String) {
        guard tools.report == nil || config.config == nil || rows.contains(where: { $0.id == agent }) else {
            return
        }
        path = [agent]
    }
}

/// What the sheet edits: a saved agent, or nil for a new one.
private struct SheetTarget: Identifiable {
    let agent: CustomAgent?
    var id: String { agent?.name ?? "" }
}
