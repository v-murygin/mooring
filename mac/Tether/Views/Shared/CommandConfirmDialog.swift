import SwiftUI
import WMKit

/// What the owner reads before the app runs a command. The default button sits on the trailing
/// side: Cancel for an install, the action for an update the owner asked for.
struct CommandConfirmDialog: View {
    let confirm: CommandConfirm
    let onConfirm: () -> Void
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(confirm.title)
                .font(.headline)
            Text(confirm.intro)
                .fixedSize(horizontal: false, vertical: true)
            Text(confirm.command)
                .font(.body.monospaced())
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(10)
                .background(Color(nsColor: .textBackgroundColor), in: .rect(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(.separator))
            VStack(alignment: .leading, spacing: 4) {
                if let line = confirm.downloadsLine {
                    Text(line)
                }
                if let line = confirm.siteLine {
                    Text(line)
                }
                Text(confirm.footer)
            }
            .font(.callout)
            .foregroundStyle(.secondary)
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
            HStack {
                Spacer()
                if confirm.cancelIsDefault {
                    confirmButton
                    Button("Cancel") { dismiss() }
                        .keyboardShortcut(.defaultAction)
                } else {
                    Button("Cancel") { dismiss() }
                    confirmButton
                        .keyboardShortcut(.defaultAction)
                }
            }
            .padding(.top, 4)
        }
        .padding(20)
        .frame(width: 460)
        .background {
            // Esc cancels whichever button takes Return.
            Button("Cancel") { dismiss() }
                .keyboardShortcut(.cancelAction)
                .hidden()
        }
    }

    private var confirmButton: some View {
        Button(confirm.confirm) {
            onConfirm()
            dismiss()
        }
    }
}

/// A command waiting for the owner's confirmation, and the title its output sheet gets.
struct ConfirmedRun: Identifiable, Equatable {
    let confirm: CommandConfirm
    let command: WmCommand
    let title: String

    var id: String { confirm.id }
}

extension View {
    /// Shows the confirm dialog for `pending`; a confirmed run starts once the dialog has
    /// closed, so the output sheet never opens over it.
    func confirmsRun(_ pending: Binding<ConfirmedRun?>) -> some View {
        modifier(ConfirmRunModifier(pending: pending))
    }
}

private struct ConfirmRunModifier: ViewModifier {
    @Binding var pending: ConfirmedRun?
    @State private var approved: ConfirmedRun?
    @Environment(ActionRunner.self) private var runner

    func body(content: Content) -> some View {
        content.sheet(item: $pending, onDismiss: start) { run in
            CommandConfirmDialog(confirm: run.confirm) { approved = run }
        }
    }

    private func start() {
        guard let run = approved else { return }
        approved = nil
        Task { await runner.run(run.command, title: run.title) }
    }
}
