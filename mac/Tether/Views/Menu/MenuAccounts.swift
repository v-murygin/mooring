import AppKit
import SwiftUI
import WMKit

/// One item per cswap account: two rings of what is used, the percentages and when the
/// most used window resets. The active account is checked; choosing another asks to switch.
struct MenuAccounts: View {
    let plan: MenuAccountsPlan
    @Environment(MenuCommands.self) private var commands

    var body: some View {
        Section("Accounts") {
            ForEach(Array(plan.items.enumerated()), id: \.offset) { _, item in
                Toggle(isOn: Binding(get: { item.checked }, set: { _ in commands.choose(item.action) })) {
                    Label {
                        Text(item.name)
                    } icon: {
                        Image(nsImage: RingsImage.make(item.account))
                    }
                    .labelStyle(.titleAndIcon)
                    Text(item.detail)
                }
                .disabled(item.action.switches && commands.accountSwitchLocked)
            }
            if plan.showsAutoSwitch {
                Text("Auto-switch on")
            }
            if let settings = plan.settingsItem {
                Button(settings) { commands.showSettings(.accounts) }
            }
        }
    }
}

/// The account's two rings as a menu item image: what is used of the 5 hour and the 7 day
/// window, drawn as `UsageRings` draws them. The image draws when the menu draws, so the colors
/// follow the menu's appearance and its highlight.
enum RingsImage {
    private static let diameter: CGFloat = 14
    private static let lineWidth: CGFloat = 3
    private static let gap: CGFloat = 6

    static func make(_ account: Account) -> NSImage {
        let windows = [account.usage?.fiveHour?.pct, account.usage?.sevenDay?.pct]
        let size = NSSize(width: diameter * 2 + gap, height: diameter)
        let image = NSImage(size: size, flipped: false) { _ in
            for (index, pct) in windows.enumerated() {
                let origin = NSPoint(x: CGFloat(index) * (diameter + gap), y: 0)
                ring(in: NSRect(origin: origin, size: NSSize(width: diameter, height: diameter)), pct: pct)
            }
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
