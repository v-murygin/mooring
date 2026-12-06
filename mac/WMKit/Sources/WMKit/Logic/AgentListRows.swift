import Foundation

/// What a row of the Agents list says about its agent; the first that applies wins.
public enum AgentListState: Equatable, Sendable {
    case notInstalled
    case notSignedIn
    case update(to: String)
    case version(String?)
}

public struct AgentListRow: Equatable, Sendable, Identifiable {
    /// "codex", or a custom agent's name.
    public let id: String
    public let name: String
    public let isCustom: Bool
    public let state: AgentListState
    /// The active account, else the first; nil when the agent reports none.
    public let account: AccountRow?
    public let hasSwitch: Bool
    public let isOn: Bool
}

public enum AgentListRows {
    /// The agent tools in report order, then the custom agents in config order.
    public static func make(
        tools: [ToolRow], accounts: [(agent: String, title: String, rows: [AccountRow])],
        custom: [CustomAgent], disabled: [String]
    ) -> [AgentListRow] {
        let builtIn = tools.filter { $0.group == "agent" }.map { tool in
            let rows = accounts.first { $0.agent == tool.id }?.rows ?? []
            return AgentListRow(
                id: tool.id, name: tool.name, isCustom: false, state: state(tool, accounts: rows),
                account: rows.first { $0.active } ?? rows.first,
                hasSwitch: CustomAgentEdit.hasSwitch(agent: tool.id, found: tool.found),
                isOn: !disabled.contains(tool.id)
            )
        }
        let added = custom.map { agent in
            AgentListRow(
                id: agent.name, name: agent.shownName, isCustom: true, state: .version(nil), account: nil,
                hasSwitch: true, isOn: !disabled.contains(agent.name)
            )
        }
        return builtIn + added
    }

    private static func state(_ tool: ToolRow, accounts: [AccountRow]) -> AgentListState {
        guard tool.found else { return .notInstalled }
        if !accounts.isEmpty, !accounts.contains(where: \.signedIn) { return .notSignedIn }
        if let latest = tool.latest?.version, tool.update == .available { return .update(to: latest) }
        return .version(tool.version)
    }
}
