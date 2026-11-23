import SwiftUI
import WMKit

/// A found tool the app never updates, on one line: its name and version, and how it updates.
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
            if let note = ToolRowDisplay.compactNote(tool) {
                Text(note)
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.tail)
            }
        }
        .help(tool.path ?? "")
        .accessibilityElement(children: .combine)
    }
}
