import AppKit
import SwiftUI
import WMKit

/// The doctor's checks: the failing ones first with their fix buttons, then the ones nobody
/// could tell, then the passed ones folded away.
struct DoctorList: View {
    @Environment(DoctorStore.self) private var doctor
    @Environment(StatusStore.self) private var status
    @Environment(ActionRunner.self) private var runner
    @Environment(SettingsRouter.self) private var router
    @Environment(MenuCommands.self) private var menu
    @State private var showsPassed = false
    @State private var asking: AgentConfirm?
    @State private var askingFor: String?
    @State private var fixResult: FixResult?
    /// Opens the preview of what Copy Diagnostics puts on the clipboard.
    let onCopy: () -> Void

    /// How the last Start or Restart from a check's fix button ended, shown under that check.
    private struct FixResult: Equatable {
        let check: String
        let ok: Bool
        let text: String
    }

    var body: some View {
        checks
            .alert(
                asking?.title ?? "",
                isPresented: Binding(get: { asking != nil }, set: { if !$0 { asking = nil } }),
                presenting: asking
            ) { confirm in
                Button(confirm.button) { Task { await fix(confirm.action, check: askingFor ?? "") } }
                    .keyboardShortcut(.defaultAction)
                Button("Cancel", role: .cancel) {}
            } message: { confirm in
                Text(confirm.message)
            }
    }

    private var checks: some View {
        Section("Checks") {
            summary
            if let report = doctor.report {
                let rows = DoctorRows(report)
                ForEach(rows.problems + rows.unknown, id: \.id) { check in
                    row(check)
                }
                if !rows.passed.isEmpty {
                    DisclosureGroup("Passed (\(rows.passed.count))", isExpanded: $showsPassed) {
                        ForEach(rows.passed, id: \.id) { check in
                            row(check)
                        }
                    }
                }
            }
        }
    }

    // MARK: Summary

    private var summary: some View {
        HStack(spacing: 10) {
            summaryLabel
            Spacer(minLength: 12)
            if doctor.running {
                ProgressView()
                    .controlSize(.small)
            }
            Button("Run Again") {
                Task { await doctor.run() }
            }
            .disabled(doctor.running || !VersionCheck.allows(.doctor, availability: status.availability))
            Button("Copy Diagnostics…", action: onCopy)
                .help("Versions, the agent's status, checks and tools, and the last 200 lines of two logs. "
                    + "No account emails, no pairing token.")
        }
    }

    @ViewBuilder
    private var summaryLabel: some View {
        if let problem = doctor.problem {
            Label(problem, systemImage: "exclamationmark.circle")
                .foregroundStyle(.secondary)
        } else if let report = doctor.report {
            let rows = DoctorRows(report)
            Text(rows.summary)
                .font(.headline)
        } else {
            Text("Running the checks")
                .foregroundStyle(.secondary)
        }
    }

    // MARK: Rows

    private func row(_ check: DoctorCheck) -> some View {
        let status = DoctorRows.status(of: check)
        return HStack(alignment: .firstTextBaseline, spacing: 10) {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                icon(status)
                VStack(alignment: .leading, spacing: 2) {
                    Text(check.title)
                        .foregroundStyle(status == .unknown ? .secondary : .primary)
                    if let detail = check.detail, !detail.isEmpty {
                        Text(detail)
                            .font(.callout)
                            .foregroundStyle(.secondary)
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if !check.ok, case .info(let text) = check.fix {
                        Text(text)
                            .font(.callout)
                            .foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if let result = fixResult, result.check == check.id {
                        Label {
                            Text(result.text)
                                .textSelection(.enabled)
                                .fixedSize(horizontal: false, vertical: true)
                        } icon: {
                            Image(systemName: result.ok ? "checkmark.circle.fill" : "xmark.circle.fill")
                                .foregroundStyle(result.ok ? .green : .red)
                        }
                        .font(.callout)
                    }
                }
            }
            .accessibilityElement(children: .combine)
            Spacer(minLength: 12)
            if !check.ok {
                fixButton(check)
            }
        }
    }

    private func icon(_ status: DoctorRowStatus) -> some View {
        let (symbol, style, label): (String, AnyShapeStyle, String) = switch status {
        case .failed(.error): ("xmark.octagon.fill", AnyShapeStyle(.red), "Problem")
        case .failed(.warn): ("exclamationmark.triangle.fill", AnyShapeStyle(.yellow), "Warning")
        case .failed(.info): ("info.circle.fill", AnyShapeStyle(.blue), "Note")
        case .unknown: ("questionmark.circle", AnyShapeStyle(.secondary), "Unknown")
        case .passed: ("checkmark.circle.fill", AnyShapeStyle(.green), "Passed")
        }
        return Image(systemName: symbol)
            .foregroundStyle(style)
            .frame(width: 18)
            .accessibilityLabel(label)
    }

    @ViewBuilder
    private func fixButton(_ check: DoctorCheck) -> some View {
        switch check.fix {
        case .action(let id, let label)?:
            if let target = DoctorRows.target(forFix: id, check: check.id) {
                let title = DoctorRows.buttonTitle(label, target: target, restartAsks: restartAsks)
                switch target {
                case .ctl(let action):
                    Button(title) { press(action, check: check.id) }
                        .disabled(reason(action) != nil)
                        .lockedHelp(reason(action))
                case .open(let tab, let action):
                    // The tab that owns the action runs it, with its own confirm and lock; the doctor
                    // runs again when this pane shows again.
                    Button(title) { router.open(tab, action: action) }
                case .signIn(let agent, let id):
                    // Terminal runs the sign-in; the doctor runs again when this pane shows again.
                    Button(title) {
                        fixResult = menu.openSignInInTerminal(agent: agent, id: id)
                            .map { FixResult(check: check.id, ok: false, text: $0) }
                    }
                }
            }
        case .copy(let text, let label)?:
            Button(label) {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(text, forType: .string)
            }
        case .info?, nil:
            EmptyView()
        }
    }

    /// Why a fix waits: another action, or for a start the Login Items block too.
    private func reason(_ action: CtlAction) -> String? {
        status.refusal(for: .ctl(action)) ?? runner.lockReason
    }

    private var restartAsks: Bool {
        if case .confirm = AgentActions.restart(agent: status.agent) { true } else { false }
    }

    /// Start runs at once; a restart asks first while sessions run, as everywhere else.
    private func press(_ action: CtlAction, check: String) {
        if action == .restart, case .confirm(let question) = AgentActions.restart(agent: status.agent) {
            askingFor = check
            asking = question
        } else {
            Task { await fix(action, check: check) }
        }
    }

    /// Runs the fix unless another action took the agent meanwhile, says how it ended under its
    /// check, and runs the doctor again.
    private func fix(_ action: CtlAction, check: String) async {
        if let reason = runner.lockReason {
            fixResult = FixResult(check: check, ok: false, text: reason)
            return
        }
        fixResult = nil
        let reply = await status.ctl(action).reply(CtlAnswer.self)
        fixResult = switch reply {
        case .ok: FixResult(check: check, ok: true, text: AgentActions.done(action))
        default: FixResult(check: check, ok: false, text: reply.message ?? "")
        }
        await doctor.run()
    }
}
