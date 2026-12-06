public enum SettingsTab: String, CaseIterable, Sendable {
    case general
    case agent
    case agents
    case connection
    case accounts
    case power
    case tools
    case diagnostics

    /// The tabs Settings shows, in order: Accounts only while cswap is found.
    public static func shown(cswapFound: Bool) -> [SettingsTab] {
        allCases.filter { $0 != .accounts || cswapFound }
    }
}
