import AppKit
import SwiftUI
import WMKit

/// One item per cswap account: two rings of what is left, the percentages and when the
/// tighter window resets. Choosing one opens Settings > Accounts.
struct MenuAccounts: View {
    let accounts: AccountsSnapshot
    let now: Date
    @Environment(MenuCommands.self) private var commands

    var body: some View {
        Section("Accounts") {
            ForEach(Array(accounts.accounts.enumerated()), id: \.offset) { _, account in
                Button {
                    commands.showSettings(.accounts)
                } label: {
                    Label {
                        Text(MenuRows.name(account))
                    } icon: {
                        Image(nsImage: RingsImage.make(account))
                    }
                    .labelStyle(.titleAndIcon)
                    Text(MenuRows.detail(account, now: now))
                }
            }
            if accounts.autoRunning {
                Text("Auto-switch on")
            }
        }
    }
}

/// The account's two rings as a menu item image: what is left of the 5 hour and the 7 day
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
        image.accessibilityDescription = [("5-hour window", windows[0]), ("7-day window", windows[1])]
            .map { name, pct in
                pct.map { "\(name): \(UsageRing.left(pct: $0)) % left" } ?? "\(name): unknown"
            }
            .joined(separator: ", ")
        return image
    }

    private static func ring(in rect: NSRect, pct: Double?) {
        let inset = rect.insetBy(dx: lineWidth / 2, dy: lineWidth / 2)
        let track = NSBezierPath(ovalIn: inset)
        track.lineWidth = lineWidth
        NSColor.quaternaryLabelColor.setStroke()
        track.stroke()
        guard let left = pct.map(UsageRing.left(pct:)), left > 0 else { return }
        let arc = NSBezierPath()
        arc.appendArc(
            withCenter: NSPoint(x: inset.midX, y: inset.midY), radius: inset.width / 2,
            startAngle: 90, endAngle: 90 - 360 * CGFloat(left) / 100, clockwise: true
        )
        arc.lineWidth = lineWidth
        arc.lineCapStyle = .round
        color(UsageRing.tone(left: left)).setStroke()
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
