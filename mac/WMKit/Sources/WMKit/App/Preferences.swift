import Foundation
import Observation

/// App-only settings in `UserDefaults`. Every read goes to the defaults, so a value
/// written from Terminal is what the next read sees; it notifies no observer.
@MainActor
@Observable
public final class Preferences {
    public enum Key {
        public static let showInMenuBar = "showInMenuBar"
        public static let showInDock = "showInDock"
        public static let notifyAgentHealth = "notifyAgentHealth"
        public static let settingsTab = "settingsTab"
        public static let didFirstLaunch = "didFirstLaunch"
    }

    @ObservationIgnored private let defaults: UserDefaults

    public init(defaults: UserDefaults) {
        self.defaults = defaults
    }

    public var showInMenuBar: Bool {
        get { read(\.showInMenuBar) { bool(Key.showInMenuBar, default: true) } }
        set {
            write(
                \.showInMenuBar, Key.showInMenuBar, newValue,
                inEffect: bool(Key.showInMenuBar, default: true)
            )
        }
    }

    public var showInDock: Bool {
        get { read(\.showInDock) { bool(Key.showInDock, default: false) } }
        set { write(\.showInDock, Key.showInDock, newValue, inEffect: bool(Key.showInDock, default: false)) }
    }

    public var notifyAgentHealth: Bool {
        get { read(\.notifyAgentHealth) { bool(Key.notifyAgentHealth, default: true) } }
        set {
            write(
                \.notifyAgentHealth, Key.notifyAgentHealth, newValue,
                inEffect: bool(Key.notifyAgentHealth, default: true)
            )
        }
    }

    public var settingsTab: SettingsTab {
        get { read(\.settingsTab) { tab() } }
        set { write(\.settingsTab, Key.settingsTab, newValue, inEffect: tab(), stored: newValue.rawValue) }
    }

    /// Set by the first launch, which tries once to register the login item.
    public var didFirstLaunch: Bool {
        get { read(\.didFirstLaunch) { bool(Key.didFirstLaunch, default: false) } }
        set {
            write(
                \.didFirstLaunch, Key.didFirstLaunch, newValue,
                inEffect: bool(Key.didFirstLaunch, default: false)
            )
        }
    }

    private func read<Value>(_ keyPath: KeyPath<Preferences, Value>, _ value: () -> Value) -> Value {
        access(keyPath: keyPath)
        return value()
    }

    /// `bool(forKey:)` also reads a launch argument such as `-showInMenuBar NO`, which
    /// arrives as text.
    private func bool(_ key: String, default value: Bool) -> Bool {
        defaults.object(forKey: key) == nil ? value : defaults.bool(forKey: key)
    }

    private func tab() -> SettingsTab {
        defaults.string(forKey: Key.settingsTab).flatMap(SettingsTab.init) ?? .general
    }

    /// Writing the value already in effect changes nothing and tells no observer: a scene
    /// that writes its binding back on every update would otherwise update forever.
    private func write<Value: Equatable>(
        _ keyPath: KeyPath<Preferences, Value>,
        _ key: String,
        _ value: Value,
        inEffect: Value,
        stored: Any? = nil
    ) {
        guard value != inEffect else { return }
        withMutation(keyPath: keyPath) {
            defaults.set(stored ?? value, forKey: key)
        }
    }
}
