import AppKit
import SwiftUI

/// The only window of a Debug build launched without both fixture arguments.
struct DebugNotConfigured: View {
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("This Debug build is not configured")
                .font(.headline)
            Text("It starts no service and reads no agent state.")
            Text("Launch it with -wmStateDir <folder> and -wmPath <fake wm> to run a fixture scenario.")
                .foregroundStyle(.secondary)
            HStack {
                Spacer()
                Button("Quit") { NSApp.terminate(nil) }
                    .keyboardShortcut(.defaultAction)
            }
        }
        .padding(20)
        .frame(width: 420, alignment: .leading)
    }
}
