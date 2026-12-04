import SwiftUI
import WMKit

/// While remote access is set: a row with what it does now, which opens Settings > Power.
struct MenuLid: View {
    @Environment(StatusStore.self) private var status
    @Environment(MenuCommands.self) private var commands

    var body: some View {
        let remote = status.agent?.keepAwake?.remote
        if RemoteAccessText.menuShows(remote) {
            MenuStateRow(title: "Remote Access", value: RemoteAccessText.menuLine(remote)) {
                commands.showSettings(.power)
            }
        }
    }
}
