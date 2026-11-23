import SwiftUI
import WMKit

/// What needs the owner, highest first: each banner is an item that does its one action,
/// with the banner's sentence under it.
struct MenuBannerItems: View {
    let banners: [MenuBanner]
    @Environment(MenuCommands.self) private var commands

    var body: some View {
        if !banners.isEmpty {
            ForEach(banners, id: \.message) { banner in
                if let button = banner.button, let action = banner.action {
                    Button {
                        commands.perform(action)
                    } label: {
                        Label(button, systemImage: Self.symbol(action))
                            .labelStyle(.titleAndIcon)
                        Text(banner.message)
                    }
                    .disabled(Self.isCtl(action) && commands.locked || action == .ctl(.start) && commands.startBlocked)
                } else {
                    Label(banner.message, systemImage: "exclamationmark.circle")
                        .labelStyle(.titleAndIcon)
                }
            }
            Divider()
        }
    }

    /// An update on offer is news, not a problem.
    private static func symbol(_ action: MenuBannerAction) -> String {
        action == .settings(.general, .updateApp) ? "arrow.down.circle" : "exclamationmark.circle"
    }

    private static func isCtl(_ action: MenuBannerAction) -> Bool {
        if case .ctl = action { true } else { false }
    }
}
