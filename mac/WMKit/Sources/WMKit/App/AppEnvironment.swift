import Foundation

/// What this launch runs against: the owner's agent, a fixture scenario
/// (Debug builds only), or nothing at all.
public enum AppEnvironment: Equatable, Sendable {
    case live(stateDir: URL)
    case fixture(Fixture)
    case notConfigured

    public struct Fixture: Equatable, Sendable {
        public let stateDir: URL
        public let wm: URL
        public let openSettings: SettingsTab?
        /// Opens the menu bar menu after launch, so it can be captured.
        public let openMenu: Bool
        public let appearance: Appearance?

        public init(
            stateDir: URL, wm: URL, openSettings: SettingsTab?, openMenu: Bool, appearance: Appearance?
        ) {
            self.stateDir = stateDir
            self.wm = wm
            self.openSettings = openSettings
            self.openMenu = openMenu
            self.appearance = appearance
        }
    }

    /// A fixture capture's appearance, whatever the Mac is set to.
    public enum Appearance: String, Sendable {
        case light
        case dark
    }

    /// Launch arguments, read through the `UserDefaults` argument domain (`-wmStateDir <dir>`).
    public enum Argument {
        public static let stateDir = "wmStateDir"
        public static let wmPath = "wmPath"
        public static let openSettings = "wmOpenSettings"
        public static let openMenu = "wmOpenMenu"
        public static let appearance = "wmAppearance"
    }

    public static func resolve(defaults: UserDefaults, home: URL, allowOverrides: Bool) -> AppEnvironment {
        guard allowOverrides else {
            return .live(stateDir: liveStateDir(home: home))
        }
        guard let stateDir = path(defaults, Argument.stateDir, isDirectory: true),
              let wm = path(defaults, Argument.wmPath, isDirectory: false)
        else {
            return .notConfigured
        }
        return .fixture(Fixture(
            stateDir: stateDir,
            wm: wm,
            openSettings: defaults.string(forKey: Argument.openSettings).flatMap(SettingsTab.init),
            openMenu: defaults.bool(forKey: Argument.openMenu),
            appearance: defaults.string(forKey: Argument.appearance).flatMap(Appearance.init)
        ))
    }

    public static func liveStateDir(home: URL) -> URL {
        home.appending(path: ".local/state/workflow-murygin", directoryHint: .isDirectory)
    }

    public var registersLoginItem: Bool {
        if case .live = self { true } else { false }
    }

    /// The defaults suite for the app's own settings; nil means the standard one.
    public var defaultsSuiteName: String? {
        if case .fixture = self { AppIdentity.fixtureDefaultsSuite } else { nil }
    }

    private static func path(_ defaults: UserDefaults, _ key: String, isDirectory: Bool) -> URL? {
        guard let text = defaults.string(forKey: key), !text.isEmpty else { return nil }
        return URL(fileURLWithPath: (text as NSString).expandingTildeInPath, isDirectory: isDirectory)
    }
}
