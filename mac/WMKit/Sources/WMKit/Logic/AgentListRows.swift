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
    /// The agent tools in report order, then the custom agents in config order. Sign-in comes
    /// from the agent's page accounts, so the list and the page agree; the account shown is only
    /// a named one, never the page's catalog placeholder.
    public static func make(
        tools: [ToolRow], status: AgentStatus?, now: Date, custom: [CustomAgent], disabled: [String]
    ) -> [AgentListRow] {
        let groups = status.map { AccountsDisplay.groups($0, now: now) } ?? []
        let builtIn = tools.filter { $0.group == "agent" }.map { tool in
            let named = groups.first { $0.agent == tool.id }?.rows ?? []
            let page = AccountsDisplay.page(agent: tool.id, status: status, now: now)
            return AgentListRow(
                id: tool.id, name: tool.name, isCustom: false, state: state(tool, page: page),
                account: named.first { $0.active } ?? named.first,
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

    private static func state(_ tool: ToolRow, page: AgentPageAccounts) -> AgentListState {
        guard tool.found else { return .notInstalled }
        if case .rows(let accounts) = page, !accounts.isEmpty, !accounts.contains(where: \.signedIn) {
            return .notSignedIn
        }
        if let latest = tool.latest?.version, tool.update == .available { return .update(to: latest) }
        return .version(tool.version)
    }
}
