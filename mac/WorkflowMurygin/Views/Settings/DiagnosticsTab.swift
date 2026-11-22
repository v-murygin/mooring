import AppKit
import SwiftUI
import WMKit

struct DiagnosticsTab: View {
    @Environment(DoctorStore.self) private var doctor
    @Environment(LogStore.self) private var logs
    @State private var showsPreview = false

    var body: some View {
        Form {
            DoctorList()
            LogViewer()
            copySection
            foldersSection
        }
        .formStyle(.grouped)
        .settingsPane()
        .task { await doctor.run() }
        // The log is read, and followed, only while the pane shows.
        .onAppear { logs.appeared() }
        .onDisappear { logs.disappeared() }
        .sheet(isPresented: $showsPreview) {
            DiagnosticsPreview()
        }
        #if DEBUG
        .onAppear {
            // A fixture capture of the preview sheet.
            if UserDefaults.standard.bool(forKey: "wmDiagnosticsPreview") {
                showsPreview = true
            }
        }
        #endif
    }

    private var copySection: some View {
        Section {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Copy diagnostics")
                    Text("Versions, the agent's status, checks and tools, and the last 200 lines of "
                        + "two logs. No account emails, no pairing token.")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 12)
                Button("Copy Diagnostics…") { showsPreview = true }
            }
        }
    }

    private var foldersSection: some View {
        Section("Folders") {
            folder(logs.stateFolder, button: "Open State Folder")
            folder(logs.configFolder, button: "Open Config Folder")
        }
    }

    private func folder(_ url: URL, button: String) -> some View {
        let exists = FileManager.default.fileExists(atPath: url.path)
        return LabeledContent {
            Button(button) { NSWorkspace.shared.open(url) }
                .disabled(!exists)
        } label: {
            Text((url.path as NSString).abbreviatingWithTildeInPath)
                .font(.callout.monospaced())
                .foregroundStyle(.secondary)
                .lineLimit(1)
                .truncationMode(.middle)
                .textSelection(.enabled)
        }
    }
}
