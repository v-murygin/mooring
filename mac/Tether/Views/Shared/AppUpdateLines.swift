import AppKit
import SwiftUI
import WMKit

/// The Terminal lines that download, check and open the app's release, with Copy.
struct AppUpdateLines: View {
    /// The release to fetch; nil for the latest.
    let version: SemVer?

    var body: some View {
        let lines = VersionCheck.appInstallLines(version: version)
        VStack(alignment: .leading, spacing: 8) {
            Text("In Terminal, download the release, check it and open it:")
            Text(lines)
                .font(.callout.monospaced())
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(8)
                .background(Color(nsColor: .textBackgroundColor), in: .rect(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(.separator))
            HStack {
                Text("Then drag Workflow Murygin to Applications, replace the old copy and open it.")
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer()
                Button("Copy") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(lines, forType: .string)
                }
            }
        }
        .padding(.vertical, 4)
    }
}
