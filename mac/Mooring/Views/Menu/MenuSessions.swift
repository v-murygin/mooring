import SwiftUI
import WMKit

/// Live sessions, newest first: a click opens one in the panel.
struct MenuSessions: View {
    let agent: AgentStatus
    let now: Date
    @Environment(MenuCommands.self) private var commands

    var body: some View {
        let rows = MenuRows.sessions(agent)
        MenuSectionLabel("Sessions")
        ForEach(rows.shown, id: \.id) { session in
            Button {
                MenuWindow.close()
                commands.openSession(session.id)
            } label: {
                HStack(spacing: 8) {
                    Circle()
                        .fill(session.waiting ? Color.orange : Color.green)
                        .frame(width: 7, height: 7)
                    Text(MenuRows.title(session)).lineLimit(1)
                    Spacer(minLength: 8)
                    Text(MenuRows.detail(session, now: now))
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }
            }
            .buttonStyle(MenuRowStyle())
            .contextMenu {
                Button("Open in Panel") { commands.openSession(session.id) }
            }
        }
        if rows.more > 0 {
            Button(MenuRows.more(rows.more)) {
                MenuWindow.close()
                commands.openPanel()
            }
            .buttonStyle(MenuRowStyle())
            .foregroundStyle(.secondary)
        }
    }
}
