import AppKit
import SwiftUI
import WMKit

extension View {
    /// Tells the status store while this view's window is on screen, so an open menu is
    /// refreshed at the faster cadence.
    func reportsMenuOpen(to status: StatusStore) -> some View {
        background(WindowOnScreen { status.menuOpen = $0 })
    }
}

private struct WindowOnScreen: NSViewRepresentable {
    let changed: (Bool) -> Void

    func makeNSView(context: Context) -> TrackingView {
        TrackingView(changed: changed)
    }

    func updateNSView(_ view: TrackingView, context: Context) {
        view.changed = changed
    }

    final class TrackingView: NSView {
        var changed: (Bool) -> Void
        private var observers: [NSObjectProtocol] = []

        init(changed: @escaping (Bool) -> Void) {
            self.changed = changed
            super.init(frame: .zero)
        }

        required init?(coder: NSCoder) { nil }

        override func viewDidMoveToWindow() {
            observers.forEach(NotificationCenter.default.removeObserver)
            observers = []
            guard let window else {
                changed(false)
                return
            }
            observers = [NSWindow.didChangeOcclusionStateNotification].map { name in
                NotificationCenter.default.addObserver(forName: name, object: window, queue: .main) {
                    [weak self, weak window] _ in
                    MainActor.assumeIsolated {
                        self?.changed(window?.occlusionState.contains(.visible) == true)
                    }
                }
            }
            changed(window.occlusionState.contains(.visible))
        }
    }
}
