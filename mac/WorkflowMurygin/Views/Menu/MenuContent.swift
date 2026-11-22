import AppKit
import SwiftUI
import WMKit

struct MenuContent: View {
    @Environment(SettingsOpener.self) private var opener
    @Environment(SettingsRouter.self) private var router
    @Environment(StatusStore.self) private var status

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(AppIdentity.name)
                .font(.headline)
            Divider()
            Button("Settings...") { opener.show(router.tab) }
            Button("Quit Workflow Murygin") { NSApp.terminate(nil) }
        }
        .padding(12)
        .frame(width: 280, alignment: .leading)
        .reportsMenuOpen(to: status)
    }
}
