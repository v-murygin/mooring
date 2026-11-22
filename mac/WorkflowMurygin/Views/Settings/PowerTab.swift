import SwiftUI
import WMKit

struct PowerTab: View {
    var body: some View {
        ContentUnavailableView(SettingsTab.power.title, systemImage: SettingsTab.power.symbol)
            .frame(width: SettingsLayout.width, height: SettingsLayout.stubHeight)
    }
}
