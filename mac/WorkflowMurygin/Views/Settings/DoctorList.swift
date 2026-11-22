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
    @State private var showsPassed = false

    var body: some View {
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
            .disabled(doctor.running)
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
            switch DoctorRows.target(forFix: id, check: check.id) {
            case .ctl(let action)?:
                Button(label) {
                    Task {
                        _ = await status.ctl(action)
                        await doctor.run()
                    }
                }
                .disabled(runner.actionsLocked)
                .lockedHelp(runner.actionsLocked)
            case .open(let tab, let action)?:
                // The tab that owns the action runs it, with its own confirm and lock; the doctor
                // runs again when this pane shows again.
                Button(label) { router.open(tab, action: action) }
            case nil:
                EmptyView()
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
}
