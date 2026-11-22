import SwiftUI
import WMKit

struct AccountsTab: View {
    var body: some View {
        ContentUnavailableView(SettingsTab.accounts.title, systemImage: SettingsTab.accounts.symbol)
            .frame(width: SettingsLayout.width, height: SettingsLayout.stubHeight)
    }
}
