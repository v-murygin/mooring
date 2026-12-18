import SwiftUI
import WMKit

/// The name the panel and Telegram show for this Mac. Rename is the only thing that renames;
/// core's refusal stays under the field.
struct RenameSheet: View {
    @Bindable var flow: RenameFlow
    @Environment(\.dismiss) private var dismiss
    @FocusState private var nameFocused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Rename This Mac")
                .font(.headline)
            Form {
                TextField(text: $flow.text, prompt: Text("MacBook")) {
                    Text("Name:")
                }
                .frame(width: 260)
                .focused($nameFocused)
                .onSubmit(rename)
                .disabled(flow.renaming)
                if let problem {
                    note(problem)
                } else {
                    Text("The panel and Telegram show this name.")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .formStyle(.columns)
            buttons
        }
        .padding(20)
        .frame(width: 420)
        .interactiveDismissDisabled(flow.renaming)
        // A field that takes focus selects its whole text, so typing replaces the name.
        .onAppear { nameFocused = true }
    }

    private var problem: String? {
        flow.failure ?? NameRule.message(flow.check) ?? flow.blocker
    }

    private func note(_ text: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            Image(systemName: flow.failure == nil ? "exclamationmark.triangle.fill" : "xmark.circle.fill")
                .foregroundStyle(flow.failure == nil ? .yellow : .red)
                .accessibilityHidden(true)
            Text(text)
                .font(.callout)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(width: 260, alignment: .leading)
    }

    private var buttons: some View {
        HStack {
            if flow.renaming {
                ProgressView()
                    .controlSize(.small)
                    .accessibilityLabel("Renaming")
            }
            Spacer()
            Button("Cancel") { dismiss() }
                .keyboardShortcut(.cancelAction)
                .disabled(flow.renaming)
            Button("Rename", action: rename)
                .keyboardShortcut(.defaultAction)
                .disabled(!flow.canRename)
        }
    }

    private func rename() {
        guard flow.canRename else { return }
        Task {
            if await flow.rename() {
                dismiss()
            }
        }
    }
}
