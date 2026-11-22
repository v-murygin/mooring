import Observation

/// The last `wm doctor` report. It runs only when asked, never on a timer.
@MainActor
@Observable
public final class DoctorStore {
    public private(set) var report: DoctorReport?
    public private(set) var running = false
    /// Why the last run gave no report.
    public private(set) var problem: String?

    @ObservationIgnored private let status: StatusStore

    public init(status: StatusStore) {
        self.status = status
    }

    /// Failed checks of severity error in the last report.
    public var errorCount: Int {
        report?.checks.count { !$0.ok && $0.level == .error } ?? 0
    }

    public func run() async {
        guard let client = status.wmClient() else {
            problem = WmOutcome.notFound.problem
            return
        }
        running = true
        let reply = await client.run(.doctor).reply(DoctorReport.self)
        running = false
        if case .ok(let report) = reply {
            self.report = report
            problem = nil
        } else {
            problem = reply.message
        }
    }
}
