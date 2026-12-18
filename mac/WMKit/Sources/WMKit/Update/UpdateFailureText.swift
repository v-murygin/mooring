import Foundation

/// What Settings > General says when an app update cannot go on.
public enum UpdateFailureText {
    public static let ghMissing = "Install GitHub CLI in Tools to update Mooring from here."
    public static let signedOut = "Sign in to GitHub CLI first: run gh auth login in Terminal."
    /// gh answers a missing repo, one this account cannot see and one without a release alike.
    public static let notVisible = "This GitHub account cannot see a Mooring release in \(VersionCheck.releaseRepo)."
    public static let damaged = "The download is damaged (checksum mismatch). Nothing was changed."
    public static let notTrusted =
        "The download is not notarized or not signed by Mooring's developer. Nothing was changed."
    public static let notOneApp = "The download does not hold exactly one app. Nothing was changed."
    public static let cannotOpen = "The download could not be opened. Nothing was changed."
    public static let busy = "Another action is running"
    public static let unreadable = "GitHub CLI gave an answer Mooring cannot read."

    public static func cannotWriteDownload(_ reason: String) -> String {
        "Cannot write the download folder: \(reason.hasSuffix(".") ? String(reason.dropLast()) : reason)."
    }

    public static func noAssets(tag: String) -> String {
        "Release \(tag) has no Mooring download."
    }

    /// Followed by the Terminal lines that update by hand.
    public static func cannotReplace(folder: String, reason: String) -> String {
        "Cannot replace Mooring in \(folder): \(reason). Update by hand:"
    }

    public static func network(_ detail: String) -> String {
        "Cannot reach GitHub: \(detail)"
    }

    /// Why a gh call failed, from its exit code and stderr.
    public enum GhFailure: Equatable, Sendable {
        case signedOut
        case notVisible
        case network(String)
    }

    public static func gh(exit: Int32, stderr: String) -> GhFailure {
        if exit == 4 || stderr.contains("gh auth login") { return .signedOut }
        if exit == 1, stderr.contains("release not found") { return .notVisible }
        let last = stderr.split(whereSeparator: \.isNewline)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .last { !$0.isEmpty }
        return .network(network(last.map { String($0.prefix(200)) } ?? "gh exited with \(exit)"))
    }
}
