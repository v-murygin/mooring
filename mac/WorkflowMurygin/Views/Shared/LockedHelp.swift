import SwiftUI
import WMKit

extension View {
    /// Says why a button is off while another action on the agent runs.
    @ViewBuilder
    func lockedHelp(_ locked: Bool) -> some View {
        if locked {
            help(ActionRunner.busyMessage)
        } else {
            self
        }
    }
}
