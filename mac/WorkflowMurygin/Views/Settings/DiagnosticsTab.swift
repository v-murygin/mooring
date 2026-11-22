import SwiftUI
import WMKit

struct DiagnosticsTab: View {
    var body: some View {
        ContentUnavailableView(SettingsTab.diagnostics.title, systemImage: SettingsTab.diagnostics.symbol)
            .frame(width: SettingsLayout.width, height: SettingsLayout.stubHeight)
    }
}
