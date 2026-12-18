import AppKit
import SwiftUI
import WMKit

/// A group per agent, one row per account: its ring of what is used, the percentages and when the
/// most used window resets. The active account is checked; choosing another Claude account asks
/// to switch, any other account opens its agent's page in Settings > Agents.
struct MenuAccounts: View {
    let plan: MenuAccountsPlan
    @Environment(MenuCommands.self) private var commands

    var body: some View {
        ForEach(plan.groups, id: \.agent) { group in
            MenuSectionLabel(group.title)
            items(group.items)
        }
        if plan.showsAutoSwitch {
            Text("Auto-switch on")
                .font(.caption)
                .foregroundStyle(.secondary)
                .padding(.horizontal, 8)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func items(_ items: [MenuAccountsPlan.Item]) -> some View {
        ForEach(Array(items.enumerated()), id: \.offset) { _, item in
            Button {
                if case .openAgent = item.action { MenuWindow.close() }
                commands.choose(item.action)
            } label: {
                HStack(spacing: 8) {
                    Image(nsImage: RingsImage.make(fiveHour: item.fiveHourPct, sevenDay: item.sevenDayPct))
                    VStack(alignment: .leading, spacing: 0) {
                        Text(item.name).lineLimit(1)
                        Text(item.detail)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                    }
                    Spacer(minLength: 4)
                    if item.checked {
                        Image(systemName: "checkmark")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(.secondary)
                    }
                }
            }
            .buttonStyle(MenuRowStyle())
            .disabled(item.action.switches && commands.accountSwitchLocked)
        }
    }
}

/// The account's ring: the more used of the 5 hour and the 7 day window, drawn as `UsageRings`
/// draws it. It draws when shown, so its colors follow the window's appearance.
enum RingsImage {
    private static let side: CGFloat = 16
    private static let lineWidth: CGFloat = 2.5

    static func make(fiveHour: Double?, sevenDay: Double?) -> NSImage {
        let windows = [fiveHour, sevenDay]
        let tighter = windows.compactMap { $0 }.max()
        let image = NSImage(size: NSSize(width: side, height: side), flipped: false) { rect in
            ring(in: rect.insetBy(dx: 1.5, dy: 1.5), pct: tighter)
            return true
        }
        image.accessibilityDescription = AccountsDisplay.ringDescription(fiveHour: windows[0], sevenDay: windows[1])
        return image
    }

    private static func ring(in rect: NSRect, pct: Double?) {
        let inset = rect.insetBy(dx: lineWidth / 2, dy: lineWidth / 2)
        let track = NSBezierPath(ovalIn: inset)
        track.lineWidth = lineWidth
        NSColor.quaternaryLabelColor.setStroke()
        track.stroke()
        guard let used = pct.map(UsageRing.used(pct:)), used > 0 else { return }
        let arc = NSBezierPath()
        arc.appendArc(
            withCenter: NSPoint(x: inset.midX, y: inset.midY), radius: inset.width / 2,
            startAngle: 90, endAngle: 90 - 360 * CGFloat(used) / 100, clockwise: true
        )
        arc.lineWidth = lineWidth
        arc.lineCapStyle = .round
        color(UsageRing.tone(used: used)).setStroke()
        arc.stroke()
    }

    private static func color(_ tone: RingTone) -> NSColor {
        switch tone {
        case .normal: .secondaryLabelColor
        case .low: .systemYellow
        case .critical: .systemRed
        }
    }
}
