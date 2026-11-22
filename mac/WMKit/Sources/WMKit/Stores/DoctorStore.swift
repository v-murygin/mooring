import Observation

/// The last `wm doctor` report. It runs only when asked, never on a timer.
@MainActor
@Observable
public final class DoctorStore {
    public private(set) var running = false
    private var lastReport: DoctorReport?
    private var lastProblem: String?

    /// The last report, while the agent still takes `wm doctor`: one that turned older or newer
    /// than the app keeps no checks or fix buttons from before.
    public var report: DoctorReport? { refusal == nil ? lastReport : nil }

    /// Why there is no report: the agent's version, or how the last run failed.
    public var problem: String? { refusal ?? lastProblem }

    private var refusal: String? { VersionCheck.refusal(.doctor, availability: status.availability) }

    @ObservationIgnored private let status: StatusStore

    public init(status: StatusStore) {
        self.status = status
    }

    /// Failed checks of severity error in the last report.
    public var errorCount: Int {
        report?.checks.count { !$0.ok && $0.level == .error } ?? 0
    }

    public func run() async {
        guard refusal == nil else {
            lastReport = nil
            return
        }
        guard let client = status.wmClient() else {
            lastProblem = WmOutcome.notFound.problem
            return
        }
        running = true
        let reply = await client.run(.doctor).reply(DoctorReport.self)
        running = false
        if case .ok(let report) = reply {
            lastReport = report
            lastProblem = nil
        } else {
            lastProblem = reply.message
        }
    }
}
