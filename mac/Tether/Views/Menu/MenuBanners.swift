import SwiftUI
import WMKit

/// What needs the owner, highest first: each banner is an item that does its one action,
/// with the banner's sentence under it.
struct MenuBannerItems: View {
    let banners: [MenuBanner]
    /// A separator under the group: the problems at the top have one, the updates at the bottom not.
    var separated = true
    @Environment(MenuCommands.self) private var commands

    var body: some View {
        if !banners.isEmpty {
            VStack(spacing: 2) {
                ForEach(banners, id: \.message) { banner in
                    row(banner)
                }
            }
            .padding(.bottom, 2)
            if separated {
                MenuSeparator()
            }
        }
    }

    @ViewBuilder private func row(_ banner: MenuBanner) -> some View {
        let symbol = banner.isUpdate ? "arrow.down.circle" : banner.action.map(Self.symbol) ?? "exclamationmark.circle"
        let label = HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: symbol)
                .foregroundStyle(symbol == "exclamationmark.circle" ? .orange : .accentColor)
            VStack(alignment: .leading, spacing: 1) {
                if let button = banner.button {
                    Text(button).fontWeight(.medium)
                }
                Text(banner.message)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        if banner.button != nil, let action = banner.action {
            Button {
                MenuWindow.close()
                commands.perform(action)
            } label: { label }
            .buttonStyle(MenuRowStyle())
            .disabled(Self.isCtl(action) && commands.locked || action == .ctl(.start) && commands.startBlocked)
        } else {
            label.padding(MenuLayout.rowPadding).frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    /// An update on offer is news, not a problem.
    /// An update or the Login Items offer is news, not a problem.
    private static func symbol(_ action: MenuBannerAction) -> String {
        switch action {
        case .settings(.general, .updateApp): "arrow.down.circle"
        case .settings(.agent, .loginItems): "info.circle"
        default: "exclamationmark.circle"
        }
    }

    private static func isCtl(_ action: MenuBannerAction) -> Bool {
        if case .ctl = action { true } else { false }
    }
}
