import SwiftUI
import WMKit

/// Two rings of what is used of an account's usage limit: the 5 hour window and the 7 day window.
struct UsageRings: View {
    let fiveHour: Double?
    let sevenDay: Double?

    var body: some View {
        HStack(spacing: 6) {
            RingView(pct: fiveHour, name: "5-hour window")
            RingView(pct: sevenDay, name: "7-day window")
        }
    }
}

private struct RingView: View {
    let pct: Double?
    let name: String

    private var used: Int? { pct.map(UsageRing.used(pct:)) }

    private var color: Color {
        switch used.map(UsageRing.tone(used:)) {
        case .low: .yellow
        case .critical: .red
        case .normal, nil: .secondary
        }
    }

    var body: some View {
        ZStack {
            Circle().stroke(.quaternary, lineWidth: 3)
            if let used {
                Circle()
                    .trim(from: 0, to: Double(used) / 100)
                    .stroke(color, style: StrokeStyle(lineWidth: 3, lineCap: .round))
                    .rotationEffect(.degrees(-90))
            }
        }
        .frame(width: 14, height: 14)
        .accessibilityElement()
        .accessibilityLabel(used.map { "\(name): \($0) % used" } ?? "\(name): unknown")
    }
}
