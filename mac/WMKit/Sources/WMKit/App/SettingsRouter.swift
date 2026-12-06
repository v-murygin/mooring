import Foundation
import Observation

public enum SettingsAction: Equatable, Sendable {
    case updateAgent
    case pairAgain
    /// Ask to connect this Mac and approve it in the panel.
    case connect
    case repair
    case installWatchdog
    /// Ask to switch the agent's LaunchAgents to this copy's launcher.
    case loginItems
    case checkCswap
    case runTool(id: String, action: String)
    /// Open this agent's page in the Agents tab.
    case showAgent(String)
    /// Download the app update on offer, its progress in General.
    case updateApp
}

/// Which Settings tab shows, the action a tab should start once it appears,
/// and a link that arrived before anything could handle it.
@MainActor
@Observable
public final class SettingsRouter {
    public var tab: SettingsTab
    public var pendingAction: SettingsAction?
    public var pendingURL: URL?
    /// A sheet holds its tab: a route waits until `release()`, and a link stays pending.
    public private(set) var held = false
    private var deferred: (tab: SettingsTab, action: SettingsAction?)?

    public init(tab: SettingsTab = .general) {
        self.tab = tab
    }

    public func open(_ tab: SettingsTab, action: SettingsAction? = nil) {
        guard !held else {
            deferred = (tab, action)
            return
        }
        self.tab = tab
        pendingAction = action
    }

    /// Keeps the tab and its sheet in place; leaving it would close the sheet under the owner.
    public func hold() {
        held = true
    }

    /// Lets routes through again; the last one that waited runs now, unless a link waits: the
    /// link wins, so Connection takes it.
    public func release() {
        held = false
        let route = pendingURL == nil ? deferred : (tab: .connection, action: nil)
        deferred = nil
        if let route {
            open(route.tab, action: route.action)
        }
    }

    public func takeAction() -> SettingsAction? {
        defer { pendingAction = nil }
        return pendingAction
    }

    public func takeURL() -> URL? {
        guard !held else { return nil }
        defer { pendingURL = nil }
        return pendingURL
    }
}
