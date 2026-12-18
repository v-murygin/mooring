import SwiftUI
import WMKit

/// What the owner reads before the app runs a command. Cancel is the default button for an install
/// the owner may not have meant; a confirm can ask otherwise. The default button is the trailing one.
struct CommandConfirmDialog: View {
    let confirm: CommandConfirm
    let onConfirm: () -> Void
    /// Runs the confirm's alternate button; without it the button is not shown.
    var onAlternate: (() -> Void)?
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
                if let alternate = confirm.alternate, let onAlternate {
                    Button(alternate) {
                        onAlternate()
                        dismiss()
                    }
                }
                Spacer()
                if !confirm.defaultsToCancel {
                    Button("Cancel") { dismiss() }
                }
                Button(confirm.confirm) {
                    onConfirm()
                    dismiss()
                }
                .keyboardShortcut(confirm.defaultsToCancel ? nil : .defaultAction)
                if confirm.defaultsToCancel {
                    Button("Cancel") { dismiss() }
                        .keyboardShortcut(.defaultAction)
                }
            }
            .padding(.top, 4)
        }
        .padding(20)
        .frame(width: 460)
        .background {
            // Esc cancels too.
            Button("Cancel") { dismiss() }
                .keyboardShortcut(.cancelAction)
                .hidden()
        }
    }
}

/// A command waiting for the owner's confirmation, the row its progress shows in, and its title.
struct ConfirmedRun: Identifiable, Equatable {
    let confirm: CommandConfirm
    let command: WmCommand
    let key: RunKey
    let title: String

    var id: String { confirm.id }
}

extension View {
    /// Shows the confirm dialog for `pending`; a confirmed run starts once the dialog has closed.
    func confirmsRun(
        _ pending: Binding<ConfirmedRun?>, onAlternate: ((ConfirmedRun) -> Void)? = nil,
        onStart: ((ConfirmedRun) -> Void)? = nil
    ) -> some View {
        modifier(ConfirmRunModifier(pending: pending, onAlternate: onAlternate, onStart: onStart))
    }
}

private struct ConfirmRunModifier: ViewModifier {
    @Binding var pending: ConfirmedRun?
    let onAlternate: ((ConfirmedRun) -> Void)?
    let onStart: ((ConfirmedRun) -> Void)?
    @State private var approved: ConfirmedRun?
    @State private var alternate: ConfirmedRun?
    @Environment(ActionRunner.self) private var runner

    func body(content: Content) -> some View {
        content.sheet(item: $pending, onDismiss: start) { run in
            CommandConfirmDialog(
                confirm: run.confirm, onConfirm: { approved = run },
                onAlternate: onAlternate.map { _ in { alternate = run } }
            )
        }
    }

    private func start() {
        if let run = alternate {
            alternate = nil
            onAlternate?(run)
        }
        guard let run = approved else { return }
        approved = nil
        onStart?(run)
        Task { await runner.run(run.command, key: run.key, title: run.title) }
    }
}
