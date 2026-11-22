import SwiftUI
import WMKit

/// The cswap access check while it runs, then how it ended. The same on every tab that offers it.
struct CswapCheckStatus: View {
    @Environment(ToolsStore.self) private var tools

    var body: some View {
        if tools.checking {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 8) {
                    ProgressView()
                        .controlSize(.small)
                    Text(CswapAccessText.checking)
                }
                Text(CswapAccessText.waitingForKeychain)
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
            .accessibilityElement(children: .combine)
        } else if let check = tools.cswapCheck {
            result(check)
        }
    }

    private func result(_ check: CswapCheck) -> some View {
        let failed = CswapAccessText.isFailure(check)
        let refused = if case .refused = check { true } else { false }
        let lines = CswapAccessText.lines(check, now: tools.now())
        return HStack(alignment: .firstTextBaseline, spacing: 8) {
            // An agent older or newer than the app is a version to update, not a failed check.
            Image(systemName: refused ? "exclamationmark.circle" : failed ? "xmark.circle.fill" : "checkmark.circle.fill")
                .foregroundStyle(refused ? Color.secondary : failed ? Color.red : Color.green)
                .accessibilityLabel(refused ? "Not run" : failed ? "Failed" : "Passed")
            VStack(alignment: .leading, spacing: 4) {
                ForEach(Array(lines.enumerated()), id: \.offset) { index, line in
                    Text(line)
                        .font(index == 0 ? .body : .callout)
                        .foregroundStyle(index == 0 ? .primary : .secondary)
                }
            }
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
        }
        .accessibilityElement(children: .combine)
    }
}
