/// A release version, `0.5.0` or `v0.5.0`; nothing else parses.
public struct SemVer: Comparable, Hashable, Sendable, CustomStringConvertible {
    public let major: Int
    public let minor: Int
    public let patch: Int

    public init(_ major: Int, _ minor: Int, _ patch: Int) {
        self.major = major
        self.minor = minor
        self.patch = patch
    }

    public init?(_ text: String) {
        guard let match = text.wholeMatch(of: /v?(\d{1,9})\.(\d{1,9})\.(\d{1,9})/),
              let major = Int(match.output.1), let minor = Int(match.output.2),
              let patch = Int(match.output.3)
        else { return nil }
        self.init(major, minor, patch)
    }

    public var description: String { "\(major).\(minor).\(patch)" }

    /// The release tag, `v0.5.0`.
    public var tag: String { "v" + description }

    public static func < (lhs: SemVer, rhs: SemVer) -> Bool {
        (lhs.major, lhs.minor, lhs.patch) < (rhs.major, rhs.minor, rhs.patch)
    }
}
