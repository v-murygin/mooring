import AppKit
import SwiftUI
import WMKit

/// Live sessions, newest first: each one opens a submenu to open it in the panel or attach to
/// it in Terminal.
struct MenuSessions: View {
    let agent: AgentStatus
    let now: Date
    @Environment(MenuCommands.self) private var commands

    var body: some View {
        let rows = MenuRows.sessions(agent)
        Section(MenuRows.heading(live: agent.sessionsLive)) {
            ForEach(rows.shown, id: \.id) { session in
                Menu {
                    Button("Open in Panel") { commands.openSession(session.id) }
                    Button("Attach in Terminal") { commands.attach(session.id) }
                        .disabled(commands.tmuxPath == nil)
                } label: {
                    Label {
                        Text(MenuRows.title(session))
                    } icon: {
                        Image(nsImage: StatusDot.image(session.waiting ? .systemOrange : .systemGreen))
                    }
                    .labelStyle(.titleAndIcon)
                    Text(MenuRows.detail(session, now: now))
                }
            }
            if rows.more > 0 {
                Button(MenuRows.more(rows.more)) { commands.openPanel() }
            }
        }
    }
}

/// A small filled dot in a menu item's image size; the row's text says the same.
enum StatusDot {
    static func image(_ color: NSColor) -> NSImage {
        NSImage(size: NSSize(width: 16, height: 16), flipped: false) { rect in
            color.setFill()
            NSBezierPath(ovalIn: rect.insetBy(dx: 4, dy: 4)).fill()
            return true
        }
    }
}
