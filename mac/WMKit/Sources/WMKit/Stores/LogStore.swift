import Darwin
import Dispatch
import Foundation
import Observation

/// A log file the viewer can show: the agent's own log and its rotated copies in the state
/// folder, and the four files launchd writes the jobs' output to.
public enum LogSource: String, CaseIterable, Sendable {
    case agent = "agent.log"
    case agent1 = "agent.log.1"
    case agent2 = "agent.log.2"
    case agent3 = "agent.log.3"
    case agentErr = "workflow-murygin-agent.err.log"
    case agentOut = "workflow-murygin-agent.out.log"
    case watchdogErr = "workflow-murygin-watchdog.err.log"
    case watchdogOut = "workflow-murygin-watchdog.out.log"

    public var inStateFolder: Bool {
        switch self {
        case .agent, .agent1, .agent2, .agent3: true
        default: false
        }
    }

    /// A rotated copy shows in the picker only while it exists.
    public var isRotated: Bool {
        switch self {
        case .agent1, .agent2, .agent3: true
        default: false
        }
    }
}

/// The log viewer: the last lines of one log file, read when it shows, and again on every
/// change while it shows and Follow is on.
@MainActor
@Observable
public final class LogStore {
    public let stateFolder: URL
    public let configFolder: URL
    /// The last lines of the chosen file.
    public private(set) var lines: [LogLine] = []
    public private(set) var fileExists = false
    /// The sources the picker offers: rotated copies only while they exist.
    public private(set) var sources: [LogSource] = LogSource.allCases.filter { !$0.isRotated }
    public var search = ""

    @ObservationIgnored private let logsFolder: URL
    @ObservationIgnored private let preferences: Preferences
    @ObservationIgnored private var visible = false
    @ObservationIgnored private var watch: DispatchSourceFileSystemObject?
    @ObservationIgnored private var rearm: Task<Void, Never>?
    @ObservationIgnored private var readings = 0
    @ObservationIgnored private var coalescing = false

    /// `logsFolder` holds the launchd output files: `~/Library/Logs` for the owner's agent.
    public init(stateFolder: URL, logsFolder: URL, configFolder: URL, preferences: Preferences) {
        self.stateFolder = stateFolder
        self.logsFolder = logsFolder
        self.configFolder = configFolder
        self.preferences = preferences
    }

    public var source: LogSource {
        get { preferences.logSource }
        set {
            preferences.logSource = newValue
            restart()
        }
    }

    public var filter: LogFilter {
        get { preferences.logFilter }
        set { preferences.logFilter = newValue }
    }

    public var follow: Bool {
        get { preferences.logFollow }
        set {
            preferences.logFollow = newValue
            restart()
        }
    }

    /// The lines the level and the search let through.
    public var shown: [LogLine] {
        let filter = filter
        let search = search.trimmingCharacters(in: .whitespaces)
        return lines.filter {
            filter.admits($0.level) && (search.isEmpty || $0.text.localizedCaseInsensitiveContains(search))
        }
    }

    public func url(_ source: LogSource) -> URL {
        (source.inStateFolder ? stateFolder : logsFolder).appending(path: source.rawValue)
    }

    public var url: URL { url(source) }

    public func appeared() {
        visible = true
        restart()
    }

    public func disappeared() {
        visible = false
        stopWatching()
    }

    /// The last `count` lines of a log as text, for the diagnostics.
    public nonisolated static func lastLines(_ url: URL, count: Int) async -> [String] {
        await Task.detached { LogReader.tail(url, maxLines: count).map(\.text) }.value
    }

    private func restart() {
        stopWatching()
        let existing = Set(LogSource.allCases.filter { LogReader.isLog(url($0)) })
        sources = LogSource.allCases.filter { !$0.isRotated || existing.contains($0) || $0 == source }
        guard visible else { return }
        reload()
        if follow {
            startWatching()
        }
    }

    private func reload() {
        readings += 1
        let reading = readings
        let url = url
        Task { [weak self] in
            let lines = await Task.detached { LogReader.tail(url) }.value
            let exists = LogReader.isLog(url)
            guard let self, reading == self.readings else { return }
            if self.lines != lines {
                self.lines = lines
            }
            self.fileExists = exists
        }
    }

    /// A file that does not exist yet, or was rotated away, is looked for again every 2 s.
    private func startWatching() {
        let fd = open(url.path, O_EVTONLY | O_NOFOLLOW)
        guard fd >= 0 else {
            scheduleRearm()
            return
        }
        let source = DispatchSource.makeFileSystemObjectSource(
            fileDescriptor: fd, eventMask: [.write, .extend, .delete, .rename, .revoke], queue: .main
        )
        source.setEventHandler { [weak self, weak source] in
            let events = source?.data ?? []
            MainActor.assumeIsolated { self?.changed(events) }
        }
        source.setCancelHandler { close(fd) }
        watch = source
        source.resume()
    }

    private func changed(_ events: DispatchSource.FileSystemEvent) {
        if !events.isDisjoint(with: [.delete, .rename, .revoke]) {
            watch?.cancel()
            watch = nil
            reload()
            scheduleRearm()
            return
        }
        // A burst of writes is one reading.
        guard !coalescing else { return }
        coalescing = true
        Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(250))
            guard let self else { return }
            self.coalescing = false
            if self.watch != nil {
                self.reload()
            }
        }
    }

    private func scheduleRearm() {
        rearm?.cancel()
        rearm = Task { [weak self] in
            try? await Task.sleep(for: .seconds(2))
            guard !Task.isCancelled, let self, self.visible, self.follow, self.watch == nil else { return }
            self.reload()
            self.startWatching()
        }
    }

    private func stopWatching() {
        watch?.cancel()
        watch = nil
        rearm?.cancel()
        rearm = nil
    }
}
