import Foundation

/// `gh release view -R <repo> --json tagName,isDraft,isPrerelease,assets`: gh's own keys,
/// camelCase, read with a plain `JSONDecoder`.
public struct GhRelease: Decodable, Sendable, Equatable {
    public let tagName: String
    public let isDraft: Bool
    public let isPrerelease: Bool
    public let assets: [GhAsset]

    public init(tagName: String, isDraft: Bool, isPrerelease: Bool, assets: [GhAsset]) {
        self.tagName = tagName
        self.isDraft = isDraft
        self.isPrerelease = isPrerelease
        self.assets = assets
    }
}

public struct GhAsset: Decodable, Sendable, Equatable {
    public let name: String
    /// Bytes.
    public let size: Int

    public init(name: String, size: Int) {
        self.name = name
        self.size = size
    }
}
