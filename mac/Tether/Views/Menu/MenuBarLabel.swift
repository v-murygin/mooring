import AppKit
import SwiftUI
import WMKit

struct MenuBarLabel: View {
    @Environment(StatusStore.self) private var status

    var body: some View {
        let state = status.menuState
        Image(nsImage: Self.glyph(state))
            .accessibilityLabel(state.accessibilityLabel)
    }

    /// The dimming is part of the image, so the status item cannot drop it; the template
    /// flag lets the system tint the alpha for light, dark and selection.
    private static func glyph(_ state: MenuState) -> NSImage {
        guard let source = NSImage(named: state.imageName) else { return NSImage() }
        guard state.appearsDisabled else {
            source.isTemplate = true
            return source
        }
        let image = NSImage(size: source.size, flipped: false) { rect in
            source.draw(in: rect, from: .zero, operation: .sourceOver, fraction: 0.45)
            return true
        }
        image.isTemplate = true
        return image
    }
}
