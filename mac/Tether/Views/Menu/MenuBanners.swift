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
                Button {
                    commands.perform(banner.action)
                } label: {
                    Label(banner.button, systemImage: "exclamationmark.circle")
                        .labelStyle(.titleAndIcon)
                    Text(banner.message)
                }
                .disabled(Self.isCtl(banner.action) && commands.locked)
            }
            Divider()
        }
    }

    private static func isCtl(_ action: MenuBannerAction) -> Bool {
        if case .ctl = action { true } else { false }
    }
}
