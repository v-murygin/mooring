import Darwin
import Foundation
import Testing
@testable import WMKit

struct BundleSwapTests {
    private static func bundle(at url: URL, version: String) throws {
        let contents = url.appending(path: "Contents", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: contents, withIntermediateDirectories: true)
        try Data(version.utf8).write(to: contents.appending(path: "version.txt"))
    }

    private static func version(at url: URL) -> String? {
        try? String(contentsOf: url.appending(path: "Contents/version.txt"), encoding: .utf8)
    }

    @Test func renameSwapSwapsTwoTempBundlesAndTheOldOneIsRemovedAfter() throws {
        let folder = TempFolder()
        let current = folder.file("Mooring.app")
        let staged = folder.file(".Mooring-update-\(UUID().uuidString)")
        try Self.bundle(at: current, version: "0.6.0")
        try Self.bundle(at: staged, version: "0.6.1")
        let inode = { (url: URL) in
            (try? FileManager.default.attributesOfItem(atPath: url.path)[.systemFileNumber] as? Int) ?? nil
        }
        let before = (current: inode(current), staged: inode(staged))

        try BundleSwap.swap(staged, with: current)

        // One rename that trades the two directory entries: each path now names the other inode.
        #expect(inode(current) == before.staged)
        #expect(inode(staged) == before.current)
        #expect(Self.version(at: current) == "0.6.1")
        #expect(Self.version(at: staged) == "0.6.0")
        try FileManager.default.removeItem(at: staged)
        #expect(!FileManager.default.fileExists(atPath: staged.path))
        #expect(Self.version(at: current) == "0.6.1")
    }

    @Test func aMissingSideRefusesAndChangesNothing() throws {
        let folder = TempFolder()
        let current = folder.file("Mooring.app")
        try Self.bundle(at: current, version: "0.6.0")
        #expect(throws: BundleSwapError(code: ENOENT)) {
            try BundleSwap.swap(folder.file(".Mooring-update-gone"), with: current)
        }
        #expect(Self.version(at: current) == "0.6.0")
    }

    @Test func anotherVolumeRefusesWithTheCopyLines() throws {
        let folder = TempFolder()
        let current = folder.file("Mooring.app")
        let staged = folder.file(".Mooring-update-\(UUID().uuidString)")
        try Self.bundle(at: current, version: "0.6.0")
        try Self.bundle(at: staged, version: "0.6.1")
        var asked: (String, String, UInt32)?
        let crossDevice: BundleSwap.Rename = { from, to, flags in
            asked = (String(cString: from), String(cString: to), flags)
            errno = EXDEV
            return -1
        }

        #expect(throws: BundleSwapError(code: EXDEV)) {
            try BundleSwap.swap(staged, with: current, rename: crossDevice)
        }
        #expect(asked?.0 == staged.path)
        #expect(asked?.1 == current.path)
        #expect(asked?.2 == UInt32(RENAME_SWAP))
        #expect(Self.version(at: current) == "0.6.0")

        let error = BundleSwapError(code: EXDEV)
        let text = UpdateFailureText.cannotReplace(folder: "/Applications", reason: error.reason)
        #expect(text == "Cannot replace Mooring in /Applications: Cross-device link. Update by hand:")
        #expect(VersionCheck.appInstallLines(version: SemVer(0, 6, 1)).contains("gh release download v0.6.1"))
    }

    @Test func theWaiterArgvIsTheOneLiteralScriptWithPidAndPathAsItems() {
        let bundle = URL(fileURLWithPath: "/Applications/Mooring $(touch x) \"q\".app", isDirectory: true)
        let argv = RelaunchWaiter.argv(pid: 4242, bundle: bundle)
        #expect(argv == [
            "/bin/sh", "-c",
            "while /bin/kill -0 \"$1\" 2>/dev/null; do /bin/sleep 0.2; done; /bin/sleep 1; for t in 1 2 3; do /usr/bin/open -n \"$2\" && exit 0; /bin/sleep 2; done; exit 1",
            "sh", "4242", "/Applications/Mooring $(touch x) \"q\".app",
        ])
    }
}
