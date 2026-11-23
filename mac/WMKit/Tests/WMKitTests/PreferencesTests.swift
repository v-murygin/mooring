import Foundation
import Observation
import Testing
import WMKit

@MainActor
struct PreferencesTests {
    @Test func defaultsAreMenuBarOnDockOffNoticesOnTabGeneral() {
        let suite = ThrowawayDefaults()
        let preferences = Preferences(defaults: suite.defaults)

        #expect(preferences.showInMenuBar)
        #expect(!preferences.showInDock)
        #expect(preferences.notifyAgentHealth)
        #expect(preferences.settingsTab == .general)
        #expect(!preferences.didFirstLaunch)
    }

    @Test func theMenuShowsAccountsUnlessTheOwnerTurnsThemOff() {
        let suite = ThrowawayDefaults()
        #expect(Preferences(defaults: suite.defaults).menuShowsAccounts)

        let preferences = Preferences(defaults: suite.defaults)
        preferences.menuShowsAccounts = false

        #expect(!Preferences(defaults: suite.defaults).menuShowsAccounts)
        #expect(suite.defaults.object(forKey: "menuShowsAccounts") as? Bool == false)
    }

    @Test func valuesRoundTrip() {
        let suite = ThrowawayDefaults()
        let first = Preferences(defaults: suite.defaults)
        first.showInMenuBar = false
        first.showInDock = true
        first.notifyAgentHealth = false
        first.settingsTab = .diagnostics
        first.didFirstLaunch = true

        let second = Preferences(defaults: suite.defaults)

        #expect(!second.showInMenuBar)
        #expect(second.showInDock)
        #expect(!second.notifyAgentHealth)
        #expect(second.settingsTab == .diagnostics)
        #expect(second.didFirstLaunch)
    }

    @Test func theKeysAreTheOnesTheTerminalWayBackUses() {
        let suite = ThrowawayDefaults()
        suite.defaults.set(false, forKey: "showInMenuBar")
        suite.defaults.set(true, forKey: "showInDock")
        suite.defaults.set(false, forKey: "notifyAgentHealth")
        suite.defaults.set("tools", forKey: "settingsTab")

        let preferences = Preferences(defaults: suite.defaults)

        #expect(!preferences.showInMenuBar)
        #expect(preferences.showInDock)
        #expect(!preferences.notifyAgentHealth)
        #expect(preferences.settingsTab == .tools)
    }

    @Test func anUnknownStoredTabFallsBackToGeneral() {
        let suite = ThrowawayDefaults()
        suite.defaults.set("no-such-tab", forKey: "settingsTab")

        #expect(Preferences(defaults: suite.defaults).settingsTab == .general)
    }

    @Test func aLaunchArgumentGivenAsTextReadsAsABool() {
        let suite = ThrowawayDefaults()
        suite.defaults.set("NO", forKey: "showInMenuBar")
        suite.defaults.set("YES", forKey: "showInDock")

        let preferences = Preferences(defaults: suite.defaults)

        #expect(!preferences.showInMenuBar)
        #expect(preferences.showInDock)
    }

    @Test func writingTheValueInEffectTellsNoObserver() {
        let suite = ThrowawayDefaults()
        let preferences = Preferences(defaults: suite.defaults)

        #expect(!notifies(preferences, reading: \.showInMenuBar) { preferences.showInMenuBar = true })
        #expect(!notifies(preferences, reading: \.showInDock) { preferences.showInDock = false })
        #expect(!notifies(preferences, reading: \.settingsTab) { preferences.settingsTab = .general })

        preferences.showInDock = true
        #expect(!notifies(preferences, reading: \.showInDock) { preferences.showInDock = true })
    }

    @Test func aRealChangeNotifies() {
        let suite = ThrowawayDefaults()
        let preferences = Preferences(defaults: suite.defaults)

        #expect(notifies(preferences, reading: \.showInMenuBar) { preferences.showInMenuBar = false })
        #expect(notifies(preferences, reading: \.showInDock) { preferences.showInDock = true })
        #expect(notifies(preferences, reading: \.settingsTab) { preferences.settingsTab = .tools })
    }

    private func notifies<Value>(
        _ preferences: Preferences, reading keyPath: KeyPath<Preferences, Value>, when write: () -> Void
    ) -> Bool {
        let changed = Flag()
        withObservationTracking {
            _ = preferences[keyPath: keyPath]
        } onChange: {
            changed.set()
        }
        write()
        return changed.isSet
    }
}

/// Set from an observation's `onChange`, which may run on any thread.
private final class Flag: @unchecked Sendable {
    private let lock = NSLock()
    private var value = false

    var isSet: Bool { lock.withLock { value } }

    func set() { lock.withLock { value = true } }
}
