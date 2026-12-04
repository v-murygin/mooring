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
        public static let menuShowsAccounts = "menuShowsAccounts"
        public static let settingsTab = "settingsTab"
        public static let didFirstLaunch = "didFirstLaunch"
        public static let logSource = "logSource"
        public static let logFilter = "logFilter"
        public static let logFollow = "logFollow"
        public static let appUpdateCheckedAt = "appUpdateCheckedAt"
        public static let appUpdatePending = "appUpdatePending"
        public static let appUpdatesAutomatic = "appUpdatesAutomatic"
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

    public var menuShowsAccounts: Bool {
        get { read(\.menuShowsAccounts) { bool(Key.menuShowsAccounts, default: true) } }
        set {
            write(
                \.menuShowsAccounts, Key.menuShowsAccounts, newValue,
                inEffect: bool(Key.menuShowsAccounts, default: true)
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

    public var logSource: LogSource {
        get { read(\.logSource) { stored(Key.logSource, default: LogSource.agent) } }
        set {
            write(
                \.logSource, Key.logSource, newValue,
                inEffect: stored(Key.logSource, default: LogSource.agent), stored: newValue.rawValue
            )
        }
    }

    public var logFilter: LogFilter {
        get { read(\.logFilter) { stored(Key.logFilter, default: LogFilter.info) } }
        set {
            write(
                \.logFilter, Key.logFilter, newValue,
                inEffect: stored(Key.logFilter, default: LogFilter.info), stored: newValue.rawValue
            )
        }
    }

    public var logFollow: Bool {
        get { read(\.logFollow) { bool(Key.logFollow, default: true) } }
        set { write(\.logFollow, Key.logFollow, newValue, inEffect: bool(Key.logFollow, default: true)) }
    }

    /// Updates install themselves: downloaded when found, put in place when no session runs.
    public var appUpdatesAutomatic: Bool {
        get { read(\.appUpdatesAutomatic) { bool(Key.appUpdatesAutomatic, default: false) } }
        set {
            write(
                \.appUpdatesAutomatic, Key.appUpdatesAutomatic, newValue,
                inEffect: bool(Key.appUpdatesAutomatic, default: false)
            )
        }
    }

    /// When a check last found the app up to date; cleared once a newer release is seen.
    public var appUpdateCheckedAt: Date? {
        get { read(\.appUpdateCheckedAt) { defaults.object(forKey: Key.appUpdateCheckedAt) as? Date } }
        set { writeOptional(\.appUpdateCheckedAt, Key.appUpdateCheckedAt, newValue) }
    }

    /// The version just swapped in, until the next launch says "Updated to" it once.
    public var appUpdatePending: String? {
        get { read(\.appUpdatePending) { defaults.string(forKey: Key.appUpdatePending) } }
        set { writeOptional(\.appUpdatePending, Key.appUpdatePending, newValue) }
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

    private func stored<Value: RawRepresentable & Sendable>(_ key: String, default value: Value) -> Value
        where Value.RawValue == String
    {
        guard let text = defaults.string(forKey: key) else { return value }
        return Value(rawValue: text) ?? value
    }

    private func tab() -> SettingsTab {
        defaults.string(forKey: Key.settingsTab).flatMap(SettingsTab.init) ?? .general
    }

    private func writeOptional<Value: Equatable>(
        _ keyPath: KeyPath<Preferences, Value?>, _ key: String, _ value: Value?
    ) {
        withMutation(keyPath: keyPath) {
            if let value { defaults.set(value, forKey: key) } else { defaults.removeObject(forKey: key) }
        }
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
