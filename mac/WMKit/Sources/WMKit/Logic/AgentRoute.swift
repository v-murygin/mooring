import Foundation

/// Which agent's page a route from the menu or the doctor opens in the Agents tab, opened once
/// per route: a route that waits for the lock must not undo the owner's Back.
public struct AgentRoute: Sendable {
    private var opened: SettingsAction?

    public init() {}

    /// The agent's page: cswap's actions open Claude Code's, an agent's tool run opens its own.
    public static func page(for action: SettingsAction) -> String? {
        switch action {
        case .showAgent(let agent): agent
        case .checkCswap, .runTool(id: "cswap", _): AccountsDisplay.claude
        case .runTool(let id, _) where CustomAgentEdit.builtIn.contains(id): id
        default: nil
        }
    }

    /// The page to push for the pending route, or nil when this route already pushed it.
    public mutating func pageToOpen(for pending: SettingsAction) -> String? {
        guard pending != opened, let agent = Self.page(for: pending) else { return nil }
        opened = pending
        return agent
    }

    /// The route ran or was dropped; the same route again opens its page again.
    public mutating func taken() {
        opened = nil
    }

    /// The page lists accounts only for an installed built-in agent.
    public static func showsAccounts(tool: ToolRow?) -> Bool {
        tool?.found == true
    }
}
