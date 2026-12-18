import Darwin
import Foundation

public struct BundleSwapError: Error, Equatable, Sendable {
    public let code: Int32

    public init(code: Int32) {
        self.code = code
    }

    /// The system's words for it, as `strerror` gives them.
    public var reason: String { String(cString: strerror(code)) }
}

/// Puts the staged copy in place of the app in one atomic rename that trades the two directory
/// entries: the app's path names a complete bundle at every instant, old or new, so a launchd
/// restart of the launcher inside it never meets a half copy. The running process keeps its
/// unlinked files.
public enum BundleSwap {
    typealias Rename = (UnsafePointer<CChar>, UnsafePointer<CChar>, UInt32) -> Int32

    public static func swap(_ staged: URL, with current: URL) throws {
        try swap(staged, with: current, rename: renamex_np)
    }

    static func swap(_ staged: URL, with current: URL, rename: Rename) throws {
        guard rename(staged.path, current.path, UInt32(RENAME_SWAP)) == 0 else {
            throw BundleSwapError(code: errno)
        }
    }
}

/// What a killed or crashed update leaves: `ditto` finishes as an orphan beside the app, the DMG
/// stays mounted under the cache and the download folder stays. The next launch clears them.
public enum UpdateSweep {
    /// Only names of exactly this shape beside the app are ever removed.
    public static func isStagedName(_ name: String) -> Bool {
        name.wholeMatch(of: /\.Mooring-update-[0-9A-F-]{36}/) != nil
    }

    public static func run(
        cache: URL,
        bundleParent: URL,
        hdiutil: URL = UpdateTools.system.hdiutil,
        runner: any ToolRunning = ProcessToolRunner(environment: [:]),
        mounts: @Sendable () -> [String] = mountedPaths
    ) async {
        let manager = FileManager.default
        // Listed before any detach, which can take a minute: a copy an update stages meanwhile stays.
        let leftovers = ((try? manager.contentsOfDirectory(atPath: bundleParent.path)) ?? []).filter(isStagedName)
        let downloads = ((try? manager.contentsOfDirectory(atPath: cache.path)) ?? [])
            .filter { $0.hasPrefix("update-") }
            .map { cache.appending(path: $0, directoryHint: .isDirectory) }
        let prefixes = Set([cache.standardizedFileURL.path, cache.resolvingSymlinksInPath().path])
            .map { $0 + "/update-" }
        var stuck: Set<String> = []
        for mount in mounts() where prefixes.contains(where: mount.hasPrefix) {
            let detached = await runner.run(hdiutil, ["detach", mount], timeout: .seconds(60))
            if detached.exit != 0 || detached.timedOut {
                stuck.insert(mount)
            }
        }
        for folder in downloads {
            // A volume that is still mounted is read-only; leave its folder for the next launch.
            let path = folder.standardizedFileURL.path + "/"
            let resolved = folder.resolvingSymlinksInPath().path + "/"
            guard !stuck.contains(where: { $0.hasPrefix(path) || $0.hasPrefix(resolved) }) else { continue }
            try? manager.removeItem(at: folder)
        }
        for name in leftovers {
            try? manager.removeItem(at: bundleParent.appending(path: name))
        }
    }

    /// Every mount point on the Mac.
    public static func mountedPaths() -> [String] {
        var list: UnsafeMutablePointer<statfs>?
        let count = getmntinfo(&list, MNT_NOWAIT)
        guard count > 0, let list else { return [] }
        return (0..<Int(count)).map { index in
            withUnsafeBytes(of: list[index].f_mntonname) { raw in
                String(decoding: raw.prefix { $0 != 0 }, as: UTF8.self)
            }
        }
    }
}
