import SwiftUI
import WMKit

/// While the Mac is set to stay awake with the lid closed: a disabled line that says so and the
/// Undo item. A failure of the last change stays under them.
struct MenuLid: View {
    @Environment(StatusStore.self) private var status
    @Environment(LidSleep.self) private var lid

    var body: some View {
        if LidText.menuShows(status.wm?.power) {
            Section {
                Text(LidText.menuLine)
                Button(LidText.undoButton) { Task { await lid.undo() } }
                    .disabled(lid.working)
                if let message = lid.message {
                    Text(message)
                }
            }
        }
    }
}
