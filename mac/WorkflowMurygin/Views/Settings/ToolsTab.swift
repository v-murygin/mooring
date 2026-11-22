import SwiftUI
import WMKit

struct ToolsTab: View {
    var body: some View {
        ContentUnavailableView(SettingsTab.tools.title, systemImage: SettingsTab.tools.symbol)
            .frame(width: SettingsLayout.width, height: SettingsLayout.stubHeight)
    }
}
