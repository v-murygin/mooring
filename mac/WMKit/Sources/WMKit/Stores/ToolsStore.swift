import Observation

/// The last `wm tools` discovery.
@MainActor
@Observable
public final class ToolsStore {
    public private(set) var report: ToolsReport?
    public private(set) var loading = false
    /// Why the last scan gave no report.
    public private(set) var problem: String?

    @ObservationIgnored private let status: StatusStore
    @ObservationIgnored private var rescan: Task<Void, Never>?

    public init(status: StatusStore) {
        self.status = status
    }

    public func load() async {
        guard let client = status.wmClient() else {
            problem = WmOutcome.notFound.problem
            return
        }
        loading = true
        let reply = await client.run(.tools).reply(ToolsReport.self)
        loading = false
        if case .ok(let report) = reply {
            self.report = report
            problem = nil
        } else {
            problem = reply.message
        }
    }

    /// Scans again every few seconds while the owner is busy outside the app, until told to stop.
    public func rescanWhileWaiting(_ waiting: Bool) {
        guard waiting else {
            rescan?.cancel()
            rescan = nil
            return
        }
        guard rescan == nil else { return }
        rescan = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: RefreshCadence.toolsRescan)
                guard !Task.isCancelled, let self else { return }
                await self.load()
            }
        }
    }
}
