import SwiftUI
import WMKit

struct SettingsRoot: View {
    @Environment(SettingsRouter.self) private var router

    var body: some View {
        Text(router.tab.rawValue.capitalized)
            .font(.title2)
            .frame(width: 520, height: 360)
    }
}
