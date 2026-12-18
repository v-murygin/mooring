import Foundation

/// The code requirement Mooring trusts: a Developer ID Application certificate of Mooring's team and
/// the exact identifier. An Apple Development build of the same team fails it.
public enum CodeRequirement {
    public static let teamID = "S5W3985ZD8"
    public static let launcherIdentifier = AppIdentity.bundleID + ".agent-launcher"

    public static func developerID(identifier: String) -> String {
        "anchor apple generic and identifier \"\(identifier)\""
            + " and certificate 1[field.1.2.840.113635.100.6.2.6] exists"
            + " and certificate leaf[field.1.2.840.113635.100.6.1.13] exists"
            + " and certificate leaf[subject.OU] = \"\(teamID)\""
    }
}
