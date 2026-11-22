import SwiftUI
import WMKit

/// Two rings of what is left of an account's usage limit: the 5 hour window and the 7 day window.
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

    private var left: Int? { pct.map(UsageRing.left(pct:)) }

    private var color: Color {
        switch left.map(UsageRing.tone(left:)) {
        case .low: .yellow
        case .critical: .red
        case .normal, nil: .secondary
        }
    }

    var body: some View {
        ZStack {
            Circle().stroke(.quaternary, lineWidth: 3)
            if let left {
                Circle()
                    .trim(from: 0, to: Double(left) / 100)
                    .stroke(color, style: StrokeStyle(lineWidth: 3, lineCap: .round))
                    .rotationEffect(.degrees(-90))
            }
        }
        .frame(width: 14, height: 14)
        .accessibilityElement()
        .accessibilityLabel(left.map { "\(name): \($0) % left" } ?? "\(name): unknown")
    }
}
