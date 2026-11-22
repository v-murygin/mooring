import Foundation

/// A defaults suite whose plist lives in a temp folder (a suite named by an absolute
/// path is that file), removed again when the test ends.
final class ThrowawayDefaults {
    let folder: URL
    let defaults: UserDefaults

    init() {
        folder = FileManager.default.temporaryDirectory.appending(path: "wm-test-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defaults = UserDefaults(suiteName: folder.appending(path: "defaults").path)!
    }

    deinit {
        try? FileManager.default.removeItem(at: folder)
    }
}
