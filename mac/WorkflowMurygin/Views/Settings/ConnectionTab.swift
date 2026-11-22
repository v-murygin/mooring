import SwiftUI
import WMKit

struct ConnectionTab: View {
    var body: some View {
        ContentUnavailableView(SettingsTab.connection.title, systemImage: SettingsTab.connection.symbol)
            .frame(width: SettingsLayout.width, height: SettingsLayout.stubHeight)
    }
}
