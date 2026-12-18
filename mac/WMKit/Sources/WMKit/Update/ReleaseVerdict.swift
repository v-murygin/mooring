/// A release of the app that can be downloaded: its version and the two assets by name.
public struct AppRelease: Equatable, Sendable {
    public let version: SemVer
    /// `Mooring-<X.Y.Z>.dmg`.
    public let dmg: String
    /// `Mooring-<X.Y.Z>.dmg.sha256`.
    public let sha: String
    /// The DMG's size in bytes, from the release.
    public let size: Int

    public init(version: SemVer, dmg: String, sha: String, size: Int) {
        self.version = version
        self.dmg = dmg
        self.sha = sha
        self.size = size
    }

    public var tag: String { version.tag }
}

/// What the latest release on GitHub means for this app.
public enum ReleaseVerdict: Equatable, Sendable {
    case upToDate
    case available(version: SemVer, dmg: String, sha: String, size: Int)
    /// A newer release without the two files the app downloads.
    case noAssets(tag: String)

    /// Only a published `vX.Y.Z` above the app is offered: never a draft, a prerelease, another
    /// tag shape or a lower version.
    public static func evaluate(_ release: GhRelease, app: SemVer) -> ReleaseVerdict {
        guard !release.isDraft, !release.isPrerelease,
              release.tagName.wholeMatch(of: /v\d{1,9}\.\d{1,9}\.\d{1,9}/) != nil,
              let version = SemVer(release.tagName), version > app
        else { return .upToDate }
        let dmg = "Mooring-\(version).dmg"
        let sha = dmg + ".sha256"
        guard let image = release.assets.first(where: { $0.name == dmg }), image.size > 0,
              release.assets.contains(where: { $0.name == sha })
        else { return .noAssets(tag: release.tagName) }
        return .available(version: version, dmg: dmg, sha: sha, size: image.size)
    }
}
