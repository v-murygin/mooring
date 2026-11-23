import Foundation
import Observation

public enum SettingsAction: Equatable, Sendable {
    case updateAgent
    case pairAgain
    /// Ask to connect this Mac and approve it in the panel.
    case connect
    case repair
    case installWatchdog
    case checkCswap
    case runTool(id: String, action: String)
}

/// Which Settings tab shows, the action a tab should start once it appears,
/// and a link that arrived before anything could handle it.
@MainActor
@Observable
public final class SettingsRouter {
    public var tab: SettingsTab
    public var pendingAction: SettingsAction?
    public var pendingURL: URL?

    public init(tab: SettingsTab = .general) {
        self.tab = tab
    }

    public func open(_ tab: SettingsTab, action: SettingsAction? = nil) {
        self.tab = tab
        pendingAction = action
    }

    public func takeAction() -> SettingsAction? {
        defer { pendingAction = nil }
        return pendingAction
    }

    public func takeURL() -> URL? {
        defer { pendingURL = nil }
        return pendingURL
    }
}
