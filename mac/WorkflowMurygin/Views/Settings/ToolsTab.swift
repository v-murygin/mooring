import AppKit
import SwiftUI
import WMKit

struct ToolsTab: View {
    @Environment(SettingsRouter.self) private var router
    @Environment(StatusStore.self) private var status
    @Environment(ToolsStore.self) private var tools
    @Environment(DoctorStore.self) private var doctor
    @Environment(ActionRunner.self) private var runner

    @State private var pendingRun: ConfirmedRun?
    @State private var copied: String?

    var body: some View {
        Form {
            if let line = tools.holderLine {
                Section {
                    Label(line, systemImage: "clock")
                        .foregroundStyle(.secondary)
                }
            }
            if let report = tools.report {
                Section("Tools") {
                    ForEach(report.tools, id: \.id) { tool in
                        row(tool)
                    }
                }
            } else {
                Section {
                    notScanned
                }
            }
            Section("Agent") {
                ForEach(derivedRows) { derived in
                    derivedRow(derived)
                }
            }
        }
        .formStyle(.grouped)
        .settingsPane()
        .confirmsRun($pendingRun)
        .task { await tools.load() }
        .onChange(of: tools.report?.busy != nil, initial: true) { _, busy in
            tools.rescanWhileWaiting(busy)
        }
        .onDisappear { tools.rescanWhileWaiting(false) }
        .onChange(of: runner.endedAt) {
            Task { await rescanAfterRun() }
        }
        .onChange(of: router.pendingAction, initial: true) { takeRoutedAction() }
        .onChange(of: tools.report) { takeRoutedAction() }
        .onChange(of: tools.locked(by: runner)) { takeRoutedAction() }
    }

    // MARK: Rows

    @ViewBuilder
    private var notScanned: some View {
        if let problem = tools.problem {
            Label(problem, systemImage: "exclamationmark.triangle")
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

    private func row(_ tool: ToolRow) -> some View {
        let lock = tools.lock(by: runner)
        let buttons = tool.actions.filter { $0.kind.value != .copy }
        let copies = tool.actions.filter { $0.kind.value == .copy }
        return VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                statusIcon(ToolRowDisplay.status(tool))
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 6) {
                        Text(tool.name)
                        if let version = tool.version {
                            Text(version)
                                .foregroundStyle(.secondary)
                        } else if !tool.found {
                            Text("Not found")
                                .foregroundStyle(.secondary)
                        }
                    }
                    detail(tool)
                }
                Spacer(minLength: 12)
                ForEach(buttons, id: \.id) { action in
                    actionButton(tool, action, lock: lock)
                }
            }
            ForEach(copies, id: \.id) { action in
                copyLine(tool, action)
                    .padding(.leading, 32)
            }
            if tool.id == "cswap" {
                cswapStatus
                    .padding(.leading, 32)
            }
        }
        .accessibilityElement(children: .contain)
    }

    @ViewBuilder
    private func detail(_ tool: ToolRow) -> some View {
        let parts = [tool.path, tool.managedBy.flatMap(managedByText)].compactMap { $0 }
        if tool.found, !parts.isEmpty {
            VStack(alignment: .leading, spacing: 1) {
                if let path = tool.path {
                    Text(path)
                        .truncationMode(.middle)
                        .lineLimit(1)
                        .help(path)
                }
                if let managed = tool.managedBy.flatMap(managedByText) {
                    Text(managed)
                }
            }
            .font(.callout)
            .foregroundStyle(.secondary)
        } else if !tool.found {
            if let reason = ToolRowDisplay.unavailableLine(tool) {
                Text(reason)
                    .font(.callout)
                    .foregroundStyle(.secondary)
            } else if tool.required {
                Text("Required by the agent")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private func managedByText(_ managedBy: String) -> String? {
        switch managedBy {
        case "native": "Installed by Claude Code"
        case "brew": "Managed by Homebrew"
        case "uv": "Managed by uv"
        case "script": "Installed by its own script"
        case "system": "Part of macOS"
        default: nil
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
                Button(action.title) { open(action) }
                    .disabled(lock != nil || (action == .check && doctor.running))
                    .help(lock?.help ?? "")
            }
        }
        .accessibilityElement(children: .contain)
    }

    private var derivedRows: [DerivedToolRow] {
        let verdict = VersionCheck.verdict(
            app: AppIdentity.version, agent: status.agent, wm: status.wm, availability: status.availability
        )
        return ToolRowDisplay.derived(doctor: doctor.report, wm: status.wm, verdict: verdict)
    }

    private func open(_ action: DerivedToolAction) {
        switch action {
        case .repair: router.open(.agent, action: .repair)
        case .updateAgent: router.open(.agent, action: .updateAgent)
        case .check: Task { await doctor.run() }
        }
    }

    // MARK: Buttons

    private func actionButton(_ tool: ToolRow, _ action: ToolAction, lock: ToolLock?) -> some View {
        let button = ToolRowDisplay.button(action, lock: lock)
        return Button(title(button, action)) { press(tool, action) }
            .disabled(!button.enabled)
            .help(button.help ?? "")
    }

    /// A run opens a confirm first, so its title ends in an ellipsis; the access check acts at once.
    private func title(_ button: ToolButton, _ action: ToolAction) -> String {
        action.kind.value == .run ? button.title + "…" : button.title
    }

    private func press(_ tool: ToolRow, _ action: ToolAction) {
        switch tools.step(for: tool, action: action, runner: runner) {
        case .confirm(let request):
            pendingRun = ConfirmedRun(confirm: request.confirm, command: request.command, title: request.title)
        case .copy(let text):
            copy(text, key: tool.id + action.id)
        case .check:
            Task { await tools.checkCswap() }
        case .refused:
            break
        }
    }

    private func copyLine(_ tool: ToolRow, _ action: ToolAction) -> some View {
        let key = tool.id + action.id
        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Text(action.label)
                    .foregroundStyle(.secondary)
                Spacer(minLength: 8)
                Button(copied == key ? "Copied" : "Copy") {
                    copy(ToolRowDisplay.copyText(action), key: key)
                }
                if let site = action.site.flatMap(Self.webURL) {
                    Button("Open Site") { NSWorkspace.shared.open(site) }
                }
            }
            (Text(ToolRowDisplay.copyText(action)).font(.callout.monospaced())
                + Text(ToolRowDisplay.copyRemainder(action) ?? "").foregroundStyle(.secondary))
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
        }
        .font(.callout)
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

    private static func webURL(_ text: String) -> URL? {
        guard let url = URL(string: text), url.scheme == "https" else { return nil }
        return url
    }

    @ViewBuilder
    private var cswapStatus: some View {
        if tools.checking {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 8) {
                    ProgressView()
                        .controlSize(.small)
                    Text(CswapAccessText.checking)
                }
                Text(CswapAccessText.waitingForKeychain)
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
            .accessibilityElement(children: .combine)
        } else if let check = tools.cswapCheck {
            let lines = CswapAccessText.lines(check, now: tools.now())
            VStack(alignment: .leading, spacing: 2) {
                Label {
                    Text(lines[0]).textSelection(.enabled)
                } icon: {
                    Image(systemName: CswapAccessText.isFailure(check) ? "xmark.circle.fill" : "checkmark.circle.fill")
                        .foregroundStyle(CswapAccessText.isFailure(check) ? Color.red : Color.green)
                }
                ForEach(Array(lines.dropFirst().enumerated()), id: \.offset) { _, line in
                    Text(line)
                        .font(.callout)
                        .foregroundStyle(.secondary)
                        .padding(.leading, 22)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    // MARK: Icons

    private func statusIcon(_ status: ToolStatus) -> some View {
        let symbol = switch status {
        case .found: "checkmark.circle.fill"
        case .missingRequired: "xmark.circle.fill"
        case .missingOptional: "minus.circle"
        }
        let style = switch status {
        case .found: AnyShapeStyle(.green)
        case .missingRequired: AnyShapeStyle(.red)
        case .missingOptional: AnyShapeStyle(.secondary)
        }
        let label = switch status {
        case .found: "Found"
        case .missingRequired: "Not found, required"
        case .missingOptional: "Not found, optional"
        }
        return Image(systemName: symbol)
            .font(.title3)
            .foregroundStyle(style)
            .frame(width: 22)
            .accessibilityLabel(label)
    }

    @ViewBuilder
    private func derivedIcon(_ status: ToolStatus?) -> some View {
        if let status {
            statusIcon(status)
        } else {
            Image(systemName: "circle.dashed")
                .font(.title3)
                .foregroundStyle(.tertiary)
                .frame(width: 22)
                .accessibilityLabel(ToolRowDisplay.notChecked)
        }
    }

    // MARK: Runs

    /// The tool a run changed is found again, and the hooks are read again after a repair.
    private func rescanAfterRun() async {
        guard let shown = runner.shown, runner.endedAt != nil else { return }
        switch shown.command {
        case .toolsRun: await tools.load()
        default: break
        }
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
