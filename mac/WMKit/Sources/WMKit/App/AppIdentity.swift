import Foundation

public enum AppIdentity {
    public static let name = "Mooring"
    /// The CLI's name in every app sentence that does not name the file it found.
    public static let cliName = "mooring"
    public static let bundleID = "com.murygin.workflow-murygin.app"
    public static let fixtureDefaultsSuite = bundleID + ".fixture"
    public static let builtInServer = URL(string: "https://agents.murygin.app")!
    /// The running app's version; 0.0.0 where the bundle has none (a test runner).
    public static let version = (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String)
        .flatMap(SemVer.init) ?? SemVer(0, 0, 0)
}
