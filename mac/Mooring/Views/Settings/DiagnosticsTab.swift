import AppKit
import SwiftUI
import WMKit

struct DiagnosticsTab: View {
    @Environment(DoctorStore.self) private var doctor
    @Environment(LogStore.self) private var logs
    @State private var showsPreview = false

    var body: some View {
        Form {
            DoctorList { showsPreview = true }
            LogViewer()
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
}
