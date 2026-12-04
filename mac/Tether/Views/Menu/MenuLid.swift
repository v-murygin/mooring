import SwiftUI
import WMKit

/// While remote access is set: one disabled line with what it does now.
struct MenuLid: View {
    @Environment(StatusStore.self) private var status

    var body: some View {
        let remote = status.agent?.keepAwake?.remote
        if RemoteAccessText.menuShows(remote) {
            Section {
                Text(RemoteAccessText.line(remote))
            }
        }
    }
}
