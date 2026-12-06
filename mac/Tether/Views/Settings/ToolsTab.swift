import AppKit
import SwiftUI
import WMKit

struct ToolsTab: View {
    @Environment(SettingsRouter.self) private var router
    @Environment(StatusStore.self) private var status
    @Environment(ToolsStore.self) private var tools
    @Environment(DoctorStore.self) private var doctor
    @Environment(ActionRunner.self) private var runner

    @Environment(MenuCommands.self) private var menu

    @State private var pendingRun: ConfirmedRun?
    @State private var copied: String?
    @State private var terminalFailure: String?

    var body: some View {
        Form {
            if let line = tools.holderLine {
                Section {
                    Label(line, systemImage: "clock")
                        .foregroundStyle(.secondary)
                }
            }
            if let failure = terminalFailure {
                Section {
                    Label(failure, systemImage: "exclamationmark.triangle")
                        .foregroundStyle(.secondary)
                }
            }
            if let report = tools.report {
                // the agents have a tab of their own
                ForEach(ToolGroups.sections(report.tools).filter { $0.0 != .agents }, id: \.0) { section, rows in
                    Section(section.title) {
                        ForEach(rows, id: \.id) { tool in
                            row(tool)
                        }
                    }
                }
            } else {
                Section {
                    notScanned
                }
            }
            Section(ToolSection.thisAgent.title) {
                ForEach(derivedRows) { derived in
                    derivedRow(derived)
                }
            }
            if tools.report != nil {
                Section {
                    updatesFooter
                }
            }
        }
        .formStyle(.grouped)
        .settingsPane()
        .confirmsRun($pendingRun, onAlternate: openInTerminal) { run in
            if case .tool(let id, _) = run.key { tools.runStarting(tool: id) }
        }
        .task { await tools.refreshOnOpen() }
        .onChange(of: tools.report?.busy != nil, initial: true) { _, busy in
            tools.rescanWhileWaiting(busy)
        }
        .onAppear { terminalFailure = nil }
        .onDisappear {
            tools.rescanWhileWaiting(false)
            tools.stopFollowingTerminalRun()
        }
        .onChange(of: router.pendingAction, initial: true) { takeRoutedAction() }
        .onChange(of: tools.report) { takeRoutedAction() }
        .onChange(of: tools.locked(by: runner)) { takeRoutedAction() }
    }

    // MARK: Rows

    @ViewBuilder
    private var notScanned: some View {
        if let problem = tools.problem {
            // The agent's version reads as the other tabs say it; a failed scan as a warning.
            Label(problem, systemImage: tools.refusal == nil ? "exclamationmark.triangle" : "exclamationmark.circle")
                .foregroundStyle(.secondary)
        } else {
            HStack(spacing: 8) {
                ProgressView()
                    .controlSize(.small)
                Text("Looking for the tools")
                    .foregroundStyle(.secondary)
            }
        }
    }

    @ViewBuilder
    private func row(_ tool: ToolRow) -> some View {
        if ToolRowDisplay.isCompact(tool) {
            CompactToolRow(tool: tool)
        } else {
            ToolRowView(tool: tool, copied: $copied, press: press, copy: copy)
        }
    }

    private var updatesFooter: some View {
        let checkNow = tools.checkNowButton(runner: runner)
        return HStack(spacing: 8) {
            Text(tools.updatesFooter)
                .font(.callout)
                .foregroundStyle(.secondary)
            Spacer(minLength: 12)
            if tools.checkingLatest {
                ProgressView()
                    .controlSize(.small)
            }
            Button(checkNow.title) { Task { await tools.checkLatest() } }
                .disabled(!checkNow.enabled)
                .help(checkNow.help ?? "")
        }
    }

    private func derivedRow(_ derived: DerivedToolRow) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            derivedIcon(derived.status)
            HStack(spacing: 6) {
                Text(derived.name)
                Text(derived.value ?? ToolRowDisplay.notChecked)
                    .foregroundStyle(.secondary)
            }
            Spacer(minLength: 12)
            if let action = derived.action {
                let lock = tools.lock(by: runner)
                Button(action.title) {
                    open(action)
                }
                    .disabled(lock != nil || (action == .check && !canCheck))
                    .help(lock?.help ?? "")
            }
        }
        .accessibilityElement(children: .contain)
    }

    /// The hooks are read by `wm doctor`, which an agent older or newer than the app does not take.
    private var canCheck: Bool {
        !doctor.running && VersionCheck.allows(.doctor, availability: status.availability)
    }

    private var verdict: VersionVerdict {
        VersionCheck.verdict(
            app: AppIdentity.version, agent: status.agent, wm: status.wm, availability: status.availability
        )
    }

    private var derivedRows: [DerivedToolRow] {
        ToolRowDisplay.derived(doctor: doctor.report, wm: status.wm, verdict: verdict, cli: status.cliName)
    }

    private func open(_ action: DerivedToolAction) {
        switch action {
        case .repair: router.open(.agent, action: .repair)
        case .updateAgent: router.open(.agent, action: .updateAgent)
        case .check: Task { await doctor.run() }
        }
    }

    // MARK: Buttons

    private func press(_ tool: ToolRow, _ action: ToolAction) {
        terminalFailure = nil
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

    // MARK: Icons

    @ViewBuilder
    private func derivedIcon(_ status: ToolStatus?) -> some View {
        if let status {
            ToolStatusIcon(status: status)
        } else {
            Image(systemName: "circle.dashed")
                .font(.title3)
                .foregroundStyle(.tertiary)
                .frame(width: 22)
                .accessibilityLabel(ToolRowDisplay.notChecked)
        }
    }

    // MARK: Runs

    /// The confirmed command, run by hand in Terminal instead; the tab shows who holds the lock
    /// meanwhile.
    private func openInTerminal(_ run: ConfirmedRun) {
        guard case .tool(let id, let action) = run.key else { return }
        terminalFailure = menu.openToolInTerminal(tool: id, action: action)
        if terminalFailure == nil { tools.startFollowingTerminalRun() }
    }

    /// A link from Diagnostics or the setup card names the tool action to start. A run still asks first;
    /// while another action holds the agent the link waits instead of being dropped.
    private func takeRoutedAction() {
        guard let report = tools.report, let pending = router.pendingAction else { return }
        let target: (tool: String, action: String)
        switch pending {
        case .runTool(let id, let action): target = (id, action)
        case .checkCswap: target = ("cswap", "check")
        default: return
        }
        guard !tools.locked(by: runner) else { return }
        _ = router.takeAction()
        guard let tool = report.tools.first(where: { $0.id == target.tool }),
              let action = tool.actions.first(where: { $0.id == target.action })
        else { return }
        press(tool, action)
    }
}
