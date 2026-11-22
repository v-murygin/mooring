import AppKit
import SwiftUI
import WMKit

/// "Copy diagnostics": the whole text, shown before it goes to the clipboard.
struct DiagnosticsPreview: View {
    @Environment(StatusStore.self) private var status
    @Environment(LogStore.self) private var logs
    @Environment(\.dismiss) private var dismiss
    @State private var text: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Copy diagnostics")
                .font(.headline)
            Text("This text goes to the clipboard when you click Copy. Account emails are left out, "
                + "and the app never reads the pairing token.")
                .fixedSize(horizontal: false, vertical: true)
            MonospacedText(text: text ?? "")
                .accessibilityLabel("Diagnostics")
                .overlay {
                    if text == nil {
                        ProgressView("Collecting")
                            .controlSize(.small)
                    }
                }
                .clipShape(.rect(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(.separator))
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }
                    .keyboardShortcut(.cancelAction)
                Button("Copy") {
                    if let text {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(text, forType: .string)
                    }
                    dismiss()
                }
                .keyboardShortcut(.defaultAction)
                .disabled(text == nil)
            }
        }
        .padding(20)
        .frame(width: 560, height: 480)
        .task {
            text = await DiagnosticsBundle.collect(status: status, logs: logs, app: Self.appVersion)
        }
    }

    private static var appVersion: String {
        let info = Bundle.main.infoDictionary
        let version = info?["CFBundleShortVersionString"] as? String ?? "unknown"
        let build = info?["CFBundleVersion"] as? String ?? "unknown"
        return "\(version) (\(build))"
    }
}
