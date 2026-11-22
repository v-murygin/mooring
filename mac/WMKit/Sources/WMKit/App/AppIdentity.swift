import Foundation

public enum AppIdentity {
    public static let name = "Workflow Murygin"
    public static let bundleID = "com.murygin.workflow-murygin.app"
    public static let fixtureDefaultsSuite = bundleID + ".fixture"
    public static let builtInServer = URL(string: "https://agents.murygin.app")!
}
