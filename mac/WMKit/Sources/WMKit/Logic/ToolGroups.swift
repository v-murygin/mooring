/// The sections of Settings > Tools, in the order they show.
public enum ToolSection: Equatable, Sendable, CaseIterable {
    case agents
    case accounts
    case system
    case helpers

    public var title: String {
        switch self {
        case .agents: "Agents"
        case .accounts: "Accounts"
        case .system: "Required"
        case .helpers: "Helpers"
        }
    }
}

/// Which section a tool shows in, by the `group` the agent gives it, so an agent or a tool this
/// app does not know yet still lists in its place.
public enum ToolGroups {
    private static let sectionOfGroup: [String: ToolSection] = [
        "agent": .agents, "accounts": .accounts, "system": .system, "helper": .helpers,
    ]

    /// The sections that have a row, each with its rows in the agent's order; a row of a group
    /// this app does not know, or of none, goes into Helpers.
    public static func sections(_ rows: [ToolRow]) -> [(ToolSection, [ToolRow])] {
        let placed = Dictionary(grouping: rows) { row in
            row.group.flatMap { sectionOfGroup[$0] } ?? .helpers
        }
        return ToolSection.allCases.compactMap { section in
            placed[section].map { (section, $0) }
        }
    }
}
