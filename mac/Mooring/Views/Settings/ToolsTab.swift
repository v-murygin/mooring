import AppKit
import SwiftUI
import WMKit

struct ToolsTab: View {
    @Environment(SettingsRouter.self) private var router
    @Environment(ToolsStore.self) private var tools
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
                // The agents and cswap, which serves only Claude's accounts, are in the Agents tab.
                let shown = ToolGroups.sections(report.tools).filter { $0.0 != .agents && $0.0 != .accounts }
                ForEach(shown, id: \.0) { section, rows in
                    Section {
                        ForEach(rows, id: \.id) { tool in
                            row(tool)
                        }
                    } header: {
                        Text(section.title)
                    } footer: {
                        if section == shown.last?.0 {
                            updatesFooter
                        }
                    }
                }
            } else {
                Section {
                    notScanned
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
        return HStack(spacing: 6) {
            Text(tools.updatesFooter)
                .foregroundStyle(.secondary)
            if tools.checkingLatest {
                ProgressView()
                    .controlSize(.mini)
            } else {
                Button(checkNow.title) { Task { await tools.checkLatest() } }
                    .buttonStyle(.link)
                    .disabled(!checkNow.enabled)
                    .help(checkNow.help ?? "")
            }
        }
        .font(.callout)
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
        case .check, .refused:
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
        guard case .runTool(let id, let action) = pending, AgentRoute.page(for: pending) == nil else { return }
        guard !tools.locked(by: runner) else { return }
        _ = router.takeAction()
        guard let tool = report.tools.first(where: { $0.id == id }),
              let action = tool.actions.first(where: { $0.id == action })
        else { return }
        press(tool, action)
    }
}
