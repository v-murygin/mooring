import SwiftUI
import WMKit

/// The server and the one-time code from the panel. Pair is the only thing that pairs; the code
/// lives in the flow until the sheet closes.
struct PairSheet: View {
    @Bindable var flow: PairFlow
    @Environment(\.dismiss) private var dismiss
    @FocusState private var codeFocused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            VStack(alignment: .leading, spacing: 6) {
                Text(flow.title)
                    .font(.headline)
                Text("Enter the code from the panel's Machines > Add machine. A code works once, "
                    + "for 10 minutes.")
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            fields
            notes
            buttons
        }
        .padding(20)
        .frame(width: 460)
        .interactiveDismissDisabled(flow.pairing)
        .task(id: flow.waitingForWm) { await flow.watchForWm() }
        .onAppear {
            if flow.code.isEmpty {
                codeFocused = true
            }
        }
    }

    private var fields: some View {
        Form {
            if !flow.usesOtherServer {
                LabeledContent("Server:") {
                    Text(AppIdentity.builtInServer.host() ?? "")
                        .textSelection(.enabled)
                }
            }
            TextField(text: $flow.code, prompt: Text("ABCD2345")) {
                Text("Code:")
                    .font(.body)
            }
            .font(.body.monospaced())
            .frame(width: 180)
            .focused($codeFocused)
            .onSubmit(pair)
            if showsCodeHint {
                Text("A pairing code is 8 letters and digits, as the panel shows it.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
            if !flow.fromLink || flow.usesOtherServer {
                DisclosureGroup("Other server", isExpanded: $flow.usesOtherServer) {
                    TextField("Server", text: $flow.otherServer, prompt: Text("https://…"))
                        .labelsHidden()
                        .frame(width: 260)
                }
                .disclosureGroupStyle(ControlColumnDisclosure())
            }
        }
        .formStyle(.columns)
        .disabled(flow.pairing)
    }

    @ViewBuilder
    private var notes: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let failure = flow.failure {
                note(failure, symbol: "xmark.circle.fill", color: .red)
            } else if flow.waitingForWm {
                progress(PairFlow.wmMissingMessage)
            } else if flow.lookingForWm {
                progress(PairFlow.lookingForWmMessage)
            } else if let blocker = flow.blocker {
                note(blocker, symbol: "exclamationmark.triangle.fill", color: .yellow)
            }
            if !flow.waitingForWm {
                Text(PairFollowUp.note(flow.followUp))
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private func progress(_ text: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            ProgressView()
                .controlSize(.small)
            Text(text)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func note(_ text: String, symbol: String, color: Color) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: symbol)
                .foregroundStyle(color)
                .accessibilityHidden(true)
            Text(text)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private var buttons: some View {
        HStack {
            if flow.pairing {
                ProgressView()
                    .controlSize(.small)
                Text("Pairing…")
                    .foregroundStyle(.secondary)
            }
            Spacer()
            Button("Cancel") { dismiss() }
                .keyboardShortcut(.cancelAction)
                .disabled(flow.pairing)
            Button("Pair", action: pair)
                .keyboardShortcut(.defaultAction)
                .disabled(!flow.canPair)
        }
    }

    private var showsCodeHint: Bool {
        let typed = flow.code.trimmingCharacters(in: .whitespaces)
        return typed.count >= PairLink.codeLength && PairLink.code(typed) == nil
    }

    private func pair() {
        guard flow.canPair else { return }
        Task {
            if await flow.pair().ok {
                dismiss()
            }
        }
    }
}

/// A disclosure triangle whose content opens under its label, so in a columns form the whole of it
/// stays in the controls column.
private struct ControlColumnDisclosure: DisclosureGroupStyle {
    func makeBody(configuration: Configuration) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Button {
                withAnimation(.snappy) { configuration.isExpanded.toggle() }
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: "chevron.right")
                        .font(.caption.weight(.semibold))
                        .rotationEffect(.degrees(configuration.isExpanded ? 90 : 0))
                        .accessibilityHidden(true)
                    configuration.label
                }
                .contentShape(.rect)
            }
            .buttonStyle(.plain)
            .accessibilityValue(configuration.isExpanded ? "Expanded" : "Collapsed")
            if configuration.isExpanded {
                configuration.content
            }
        }
    }
}
