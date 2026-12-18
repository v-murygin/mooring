import Foundation
import Testing
import WMKit

struct ReleaseVerdictTests {
    private static func release(
        _ tag: String, draft: Bool = false, prerelease: Bool = false, assets: [GhAsset]? = nil
    ) -> GhRelease {
        let version = tag.hasPrefix("v") ? String(tag.dropFirst()) : tag
        return GhRelease(
            tagName: tag, isDraft: draft, isPrerelease: prerelease,
            assets: assets ?? [
                GhAsset(name: "Mooring-\(version).dmg", size: 9_123_456),
                GhAsset(name: "Mooring-\(version).dmg.sha256", size: 83),
            ]
        )
    }

    @Test func theContractFixtureIsANewerRelease() throws {
        let data = try Data(contentsOf: ContractFiles.folder.appending(path: "gh-release-view.json"))
        let release = try JSONDecoder().decode(GhRelease.self, from: data)
        #expect(ReleaseVerdict.evaluate(release, app: SemVer(0, 6, 0)) == .available(
            version: SemVer(0, 6, 1), dmg: "Mooring-0.6.1.dmg", sha: "Mooring-0.6.1.dmg.sha256", size: 9_123_456
        ))
    }

    @Test func upToDate() {
        #expect(ReleaseVerdict.evaluate(Self.release("v0.6.0"), app: SemVer(0, 6, 0)) == .upToDate)
    }

    @Test func newer() {
        #expect(ReleaseVerdict.evaluate(Self.release("v0.7.0"), app: SemVer(0, 6, 9)) == .available(
            version: SemVer(0, 7, 0), dmg: "Mooring-0.7.0.dmg", sha: "Mooring-0.7.0.dmg.sha256", size: 9_123_456
        ))
    }

    @Test func prereleaseAndDraftIgnored() {
        #expect(ReleaseVerdict.evaluate(Self.release("v0.7.0", prerelease: true), app: SemVer(0, 6, 0)) == .upToDate)
        #expect(ReleaseVerdict.evaluate(Self.release("v0.7.0", draft: true), app: SemVer(0, 6, 0)) == .upToDate)
    }

    @Test func aLowerVersionIsNeverOffered() {
        #expect(ReleaseVerdict.evaluate(Self.release("v0.5.9"), app: SemVer(0, 6, 0)) == .upToDate)
    }

    @Test func missingAssetsIsNoAssets() {
        let noSum = Self.release("v0.7.0", assets: [GhAsset(name: "Mooring-0.7.0.dmg", size: 10)])
        let noImage = Self.release("v0.7.0", assets: [GhAsset(name: "Mooring-0.7.0.dmg.sha256", size: 83)])
        let otherName = Self.release("v0.7.0", assets: [
            GhAsset(name: "WM-0.7.0.dmg", size: 10), GhAsset(name: "WM-0.7.0.dmg.sha256", size: 83),
        ])
        let empty = Self.release("v0.7.0", assets: [
            GhAsset(name: "Mooring-0.7.0.dmg", size: 0), GhAsset(name: "Mooring-0.7.0.dmg.sha256", size: 83),
        ])
        for release in [noSum, noImage, otherName, empty] {
            #expect(ReleaseVerdict.evaluate(release, app: SemVer(0, 6, 0)) == .noAssets(tag: "v0.7.0"))
        }
    }

    @Test(arguments: ["0.7.0", "v0.7", "v0.7.0-rc1", "mooring-v0.7.0", "v0.7.0.1", "V0.7.0"])
    func aTagThatIsNotVXYZIsIgnored(tag: String) {
        #expect(ReleaseVerdict.evaluate(Self.release(tag), app: SemVer(0, 6, 0)) == .upToDate)
    }
}
