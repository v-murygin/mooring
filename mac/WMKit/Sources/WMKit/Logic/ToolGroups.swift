/// The sections of Settings > Tools, in the order they show.
public enum ToolSection: Equatable, Sendable, CaseIterable {
    case neededToRun
    case accounts
    case helpers
    /// The hooks and the agent itself: rows that are not `wm tools` entries.
    case thisAgent

    public var title: String {
        switch self {
        case .neededToRun: "Needed to run"
        case .accounts: "Accounts"
        case .helpers: "Helpers"
        case .thisAgent: "This agent"
        }
    }
}

/// Which section a tool shows in, by its id, so an agent that knows more tools than this app
/// still lists them.
public enum ToolGroups {
    private static let order: [(ToolSection, [String])] = [
        (.neededToRun, ["claude", "tmux", "git"]),
        (.accounts, ["cswap"]),
        (.helpers, ["uv", "gh", "brew"]),
    ]

    /// The sections that have a row, each with its rows in the order of the tab; a tool this app
    /// does not know goes last in Helpers.
    public static func sections(_ rows: [ToolRow]) -> [(ToolSection, [ToolRow])] {
        let known = Set(order.flatMap(\.1))
        return order.compactMap { section, ids in
            var members = ids.compactMap { id in rows.first { $0.id == id } }
            if section == .helpers {
                members += rows.filter { !known.contains($0.id) }
            }
            return members.isEmpty ? nil : (section, members)
        }
    }
}
