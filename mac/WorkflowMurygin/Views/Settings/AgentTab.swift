import SwiftUI
import WMKit

struct AgentTab: View {
    var body: some View {
        ContentUnavailableView(SettingsTab.agent.title, systemImage: SettingsTab.agent.symbol)
            .frame(width: SettingsLayout.width, height: SettingsLayout.stubHeight)
    }
}
