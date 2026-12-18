import AppKit
import SwiftUI

/// The menu bar window's sizes and the two button looks every row uses.
enum MenuLayout {
    static let width: CGFloat = 300
    static let rowPadding = EdgeInsets(top: 4, leading: 8, bottom: 4, trailing: 8)
    static let outerPadding: CGFloat = 6
}

/// A full-width row that highlights under the pointer, as a menu item does.
struct MenuRowStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        Row(configuration: configuration)
    }

    private struct Row: View {
        let configuration: ButtonStyleConfiguration
        @State private var hovering = false
        @Environment(\.isEnabled) private var enabled

        var body: some View {
            configuration.label
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(MenuLayout.rowPadding)
                .contentShape(Rectangle())
                .background {
                    RoundedRectangle(cornerRadius: 5)
                        .fill(hovering && enabled ? Color.primary.opacity(configuration.isPressed ? 0.16 : 0.09) : .clear)
                }
                .opacity(enabled ? 1 : 0.45)
                .onHover { hovering = $0 }
        }
    }
}

/// A small icon button for the header, with its name as the tooltip.
struct MenuIconButton: View {
    let title: String
    let symbol: String
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: 12, weight: .medium))
                .frame(width: 24, height: 24)
        }
        .buttonStyle(IconStyle())
        .help(title)
    }

    private struct IconStyle: ButtonStyle {
        func makeBody(configuration: Configuration) -> some View {
            Icon(configuration: configuration)
        }

        private struct Icon: View {
            let configuration: ButtonStyleConfiguration
            @State private var hovering = false
            @Environment(\.isEnabled) private var enabled

            var body: some View {
                configuration.label
                    .foregroundStyle(.secondary)
                    .background {
                        Circle().fill(hovering && enabled ? Color.primary.opacity(configuration.isPressed ? 0.18 : 0.1) : .clear)
                    }
                    .contentShape(Circle())
                    .opacity(enabled ? 1 : 0.35)
                    .onHover { hovering = $0 }
            }
        }
    }
}

/// A small group label, as a menu's section header.
struct MenuSectionLabel: View {
    let title: String

    init(_ title: String) {
        self.title = title
    }

    var body: some View {
        Text(title)
            .font(.caption.weight(.medium))
            .foregroundStyle(.secondary)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 8)
            .padding(.top, 6)
            .padding(.bottom, 1)
    }
}

/// A hairline between groups, inset as a menu's separator.
struct MenuSeparator: View {
    var body: some View {
        Divider().padding(.horizontal, 8).padding(.vertical, 4)
    }
}

/// The menu bar window, as `Reader` found it, so an action can close it the way a menu closes
/// after a click.
@MainActor
enum MenuWindow {
    private static weak var window: NSWindow?

    static func close() {
        window?.close()
    }

    /// Put in the window's content to find the window.
    struct Reader: NSViewRepresentable {
        func makeNSView(context: Context) -> NSView {
            let view = NSView()
            DispatchQueue.main.async { MenuWindow.window = view.window }
            return view
        }

        func updateNSView(_ nsView: NSView, context: Context) {
            if let window = nsView.window {
                MenuWindow.window = window
            }
        }
    }
}
