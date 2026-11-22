import SwiftUI
import WMKit

enum SettingsLayout {
    static let width: CGFloat = 560
    static let stubHeight: CGFloat = 320
    static let outputSheetHeight: CGFloat = 400
    /// The window's title bar and toolbar of panes above a pane.
    static let chromeHeight: CGFloat = 120

    /// The tallest pane the screen shows whole; a taller one scrolls.
    @MainActor
    static var maxPaneHeight: CGFloat {
        (NSScreen.main?.visibleFrame.height ?? 800) - chromeHeight
    }
}

extension View {
    /// A form pane as tall as its content, up to what the screen shows; past that it scrolls.
    func settingsPane() -> some View {
        modifier(SettingsPaneSize())
    }
}

private struct SettingsPaneSize: ViewModifier {
    @State private var contentHeight: CGFloat?
    @Environment(ActionRunner.self) private var runner

    /// A sheet hangs from the top of the pane, so a short pane grows while the output sheet shows.
    private var floor: CGFloat {
        runner.shown == nil ? 0 : SettingsLayout.outputSheetHeight + 20
    }

    func body(content: Content) -> some View {
        content
            .onScrollGeometryChange(for: CGFloat.self) { geometry in
                geometry.contentSize.height
            } action: { _, height in
                contentHeight = height
            }
            .frame(
                width: SettingsLayout.width,
                height: min(
                    max(contentHeight ?? SettingsLayout.stubHeight, floor), SettingsLayout.maxPaneHeight
                )
            )
    }
}

extension SettingsTab {
    var title: String {
        switch self {
        case .general: "General"
        case .agent: "Agent"
        case .connection: "Connection"
        case .accounts: "Accounts"
        case .power: "Power"
        case .tools: "Tools"
        case .diagnostics: "Diagnostics"
        }
    }

    var symbol: String {
        switch self {
        case .general: "gearshape"
        case .agent: "cpu"
        case .connection: "network"
        case .accounts: "person.2"
        case .power: "bolt"
        case .tools: "wrench.and.screwdriver"
        case .diagnostics: "stethoscope"
        }
    }
}

struct SettingsRoot: View {
    @Environment(SettingsRouter.self) private var router
    @Environment(Preferences.self) private var preferences
    @Environment(StatusStore.self) private var status
    @Environment(ToolsStore.self) private var tools
    @Environment(ActionRunner.self) private var runner

    var body: some View {
        @Bindable var router = router
        TabView(selection: $router.tab) {
            ForEach(shownTabs, id: \.self) { tab in
                Tab(tab.title, systemImage: tab.symbol, value: tab) {
                    pane(tab)
                }
            }
        }
        .sheet(isPresented: outputShown) {
            OutputSheet(runner: runner)
        }
        .onChange(of: router.tab, initial: true) { _, tab in
            preferences.settingsTab = tab
        }
        .onChange(of: shownTabs, initial: true) {
            if !shownTabs.contains(router.tab) {
                router.tab = .general
            }
        }
        .onAppear { status.settingsOpen = true }
        .onDisappear { status.settingsOpen = false }
        .task(id: status.availability) {
            if status.availability == .ready {
                await tools.load()
            }
        }
    }

    /// Accounts shows while cswap is found; before the first scan, while the agent has seen it.
    private var shownTabs: [SettingsTab] {
        let found = tools.report.map { $0.tools.contains { $0.id == "cswap" && $0.found } }
        return SettingsTab.shown(cswapFound: found ?? (status.agent?.cswapVersion != nil))
    }

    private var outputShown: Binding<Bool> {
        Binding(
            get: { runner.shown != nil },
            set: { if !$0 { runner.dismiss() } }
        )
    }

    @ViewBuilder
    private func pane(_ tab: SettingsTab) -> some View {
        switch tab {
        case .general: GeneralTab()
        case .agent: AgentTab()
        case .connection: ConnectionTab()
        case .accounts: AccountsTab()
        case .power: PowerTab()
        case .tools: ToolsTab()
        case .diagnostics: DiagnosticsTab()
        }
    }
}
