import AppKit
import SwiftUI
import WMKit

/// Opens the Settings window. `openSettings` exists only inside a view, so a hidden,
/// long-lived window holds one; with both icons off it is the app's only view, and it
/// is also the scene that receives links, or a link launch would leave no view at all.
@MainActor
@Observable
final class SettingsOpener {
    enum Activation {
        /// A launch from a terminal or a script is not granted activation; only
        /// ignoring other apps brings Settings to the front there.
        case launch
        /// The system has already activated the app (Finder, Spotlight, a click).
        case granted
    }

    @ObservationIgnored private let router: SettingsRouter
    @ObservationIgnored private var openSettings: OpenSettingsAction?
    @ObservationIgnored private var waiting: Activation?

    init(router: SettingsRouter) {
        self.router = router
    }

    func show(_ tab: SettingsTab, action: SettingsAction? = nil, activation: Activation = .granted) {
        router.open(tab, action: action)
        guard let openSettings else {
            waiting = activation
            return
        }
        perform(openSettings, activation)
    }

    fileprivate func attach(_ action: OpenSettingsAction) {
        openSettings = action
        if let waiting {
            self.waiting = nil
            perform(action, waiting)
        }
    }

    /// Runs on the next turn of the main loop: opening Settings while SwiftUI is still
    /// building the launch scenes sends its scene graph into an endless update.
    private func perform(_ openSettings: OpenSettingsAction, _ activation: Activation) {
        DispatchQueue.main.async {
            switch activation {
            case .launch: NSApp.activate(ignoringOtherApps: true)
            case .granted: NSApp.activate()
            }
            openSettings()
        }
    }
}

enum KeepaliveWindow {
    static let id = "keepalive"

    @MainActor
    static func hide() {
        NSApp.windows.first { $0.identifier?.rawValue == id }?.orderOut(nil)
    }
}

struct KeepaliveView: View {
    let services: AppServices
    @Environment(\.openSettings) private var openSettings
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        Color.clear
            .frame(width: 1, height: 1)
            .background(WindowHider())
            .onAppear {
                services.opener.attach(openSettings)
                if case .fixture(let fixture) = services.environment, fixture.menuWindow {
                    NSApp.activate(ignoringOtherApps: true)
                    openWindow(id: MenuWindow.id)
                }
            }
            .onOpenURL { url in
                services.router.pendingURL = url
                services.opener.show(.connection, activation: .launch)
                // Delivering a link orders this window front again.
                DispatchQueue.main.async { KeepaliveWindow.hide() }
            }
    }
}

/// Hides its window without closing it, so the view and its environment actions stay alive.
private struct WindowHider: NSViewRepresentable {
    func makeNSView(context: Context) -> NSView {
        let view = NSView()
        DispatchQueue.main.async {
            guard let window = view.window else { return }
            window.styleMask = [.borderless]
            window.alphaValue = 0
            window.ignoresMouseEvents = true
            window.isExcludedFromWindowsMenu = true
            window.collectionBehavior = [.transient, .ignoresCycle, .stationary]
            window.orderOut(nil)
        }
        return view
    }

    func updateNSView(_ nsView: NSView, context: Context) {}
}
