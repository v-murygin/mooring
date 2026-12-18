import SwiftUI
import WMKit

/// A found tool the app never updates, on one line: its name and version. How it updates and
/// its path are in the hover.
struct CompactToolRow: View {
    let tool: ToolRow

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            ToolStatusIcon(status: ToolRowDisplay.status(tool))
            HStack(spacing: 6) {
                Text(tool.name)
                if let version = tool.version {
                    Text(version)
                        .foregroundStyle(.secondary)
                }
            }
            Spacer(minLength: 12)
        }
        .help([ToolRowDisplay.compactNote(tool), tool.path].compactMap { $0 }.joined(separator: "\n"))
        .accessibilityElement(children: .combine)
    }
}
