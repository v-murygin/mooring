import Darwin
import Dispatch
import Foundation

/// Calls `onChange` when an entry of a directory is added, removed or renamed over. A watch
/// on a file itself would end at the first atomic rename that replaces it.
@MainActor
public final class DirectoryWatcher {
    private let url: URL
    private let onChange: @MainActor () -> Void
    private var source: DispatchSourceFileSystemObject?

    public init(url: URL, onChange: @escaping @MainActor () -> Void) {
        self.url = url
        self.onChange = onChange
    }

    deinit {
        source?.cancel()
    }

    public var isWatching: Bool { source != nil }

    /// False while the directory cannot be opened, for example before it exists.
    @discardableResult
    public func start() -> Bool {
        guard source == nil else { return true }
        let fd = open(url.path, O_EVTONLY)
        guard fd >= 0 else { return false }
        let source = DispatchSource.makeFileSystemObjectSource(
            fileDescriptor: fd, eventMask: [.write, .delete, .rename], queue: .main
        )
        source.setEventHandler { [weak self, weak source] in
            let events = source?.data ?? []
            MainActor.assumeIsolated { self?.handle(events) }
        }
        source.setCancelHandler { close(fd) }
        self.source = source
        source.resume()
        return true
    }

    public func stop() {
        source?.cancel()
        source = nil
    }

    private func handle(_ events: DispatchSource.FileSystemEvent) {
        // The directory itself was removed or moved: the next start opens its new self.
        if !events.isDisjoint(with: [.delete, .rename]) {
            stop()
        }
        onChange()
    }
}
