import SwiftUI
import WMKit

extension View {
    /// Says why a button is off while another action on the agent runs, naming that action.
    @ViewBuilder
    func lockedHelp(_ reason: String?) -> some View {
        if let reason {
            help(reason)
        } else {
            self
        }
    }
}
