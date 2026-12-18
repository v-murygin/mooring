import Foundation
import Testing
import WMKit

struct PairFollowUpTests {
    private func job(plist: Bool, loaded: Bool?, running: Bool?) throws -> JobState {
        let object: [String: Any] = [
            "label": "com.murygin.workflow-murygin.agent", "plist": plist, "plist_current": plist,
            "loaded": loaded as Any? ?? NSNull(), "running": running as Any? ?? NSNull(),
            "pid": running == true ? 4321 : NSNull(), "enabled": loaded as Any? ?? NSNull(),
        ]
        let data = try JSONSerialization.data(withJSONObject: object)
        return try ContractDecoder.make().decode(JobState.self, from: data)
    }

    @Test func aMissingAgentPlistInstallsTheLaunchAgents() throws {
        #expect(ConnectFollowUp.next(
            jobs: try job(plist: false, loaded: false, running: false), running: false, launcher: .keep
        ) == .install(watchdog: true))
        #expect(ConnectFollowUp.next(jobs: nil, running: false, launcher: .keep) == .install(watchdog: true))
    }

    @Test func aRunningAgentRestarts() throws {
        let agent = try job(plist: true, loaded: true, running: true)

        #expect(ConnectFollowUp.next(jobs: agent, running: true, launcher: .keep) == .ctl(.restart))
    }

    @Test func aStoppedAgentStarts() throws {
        let agent = try job(plist: true, loaded: false, running: false)

        #expect(ConnectFollowUp.next(jobs: agent, running: false, launcher: .keep) == .ctl(.start))
    }

    @Test func aJobLaunchdDidNotDescribeIsNotTakenForStopped() throws {
        let agent = try job(plist: true, loaded: nil, running: nil)

        #expect(PairFollowUp.running(agent) == true)
        #expect(ConnectFollowUp.next(jobs: agent, running: PairFollowUp.running(agent), launcher: .keep) == .ctl(.restart))
        #expect(PairFollowUp.running(try job(plist: true, loaded: true, running: false)) == false)
    }

    @Test func eachFollowUpSaysWhatItDoes() {
        #expect(PairFollowUp.title(.install(watchdog: true)) == "Install the LaunchAgents")
        #expect(PairFollowUp.title(.ctl(.restart)) == "Restart the agent")
        #expect(PairFollowUp.title(.ctl(.start)) == "Start the agent")
        #expect(PairFollowUp.note(.ctl(.restart))
            == "After pairing, the app restarts the agent so it uses the new pairing.")
    }
}

@MainActor
struct FollowUpLauncherTests {
    private let home = URL(fileURLWithPath: "/Users/owner", isDirectory: true)
    private let state = TempFolder()
    private let own = URL(fileURLWithPath: "/Users/owner/Applications/Mooring.app/Contents/MacOS/agent-launcher")

    /// A Mac whose LaunchAgents are not installed yet.
    private func status() async throws -> (StatusStore, ActionRunner, FakeWm) {
        var object = try ContractFiles.object("wm-status-v1.json")
        var jobs = object["jobs"] as! [String: [String: Any]]
        for key in ["agent", "watchdog"] {
            jobs[key]?["plist"] = false
            jobs[key]?["program"] = NSNull()
            jobs[key]?["launcher"] = NSNull()
        }
        object["jobs"] = jobs
        let fake = try FakeWm(answering: String(decoding: try ContractFiles.json(object), as: UTF8.self))
        let client = WmClient(wm: fake.url, home: home, user: "owner", sshAuthSock: nil)
        let status = StatusStore(stateDir: state.url, client: client, isAlive: { _ in true })
        await status.refresh()
        return (status, ActionRunner(status: status), fake)
    }

    @Test func whileBlockedTheFollowUpNeverStartsOrInstalls() throws {
        let job = try JSONSerialization.data(withJSONObject: [
            "label": "com.murygin.workflow-murygin.agent", "plist": true, "plist_current": true, "loaded": false,
            "running": false, "pid": NSNull(), "enabled": true,
        ] as [String: Any])
        let stopped = try ContractDecoder.make().decode(JobState.self, from: job)

        #expect(ConnectFollowUp.next(jobs: stopped, running: false, launcher: .keep, blocked: true) == nil)
        #expect(ConnectFollowUp.next(jobs: nil, running: false, launcher: .keep, blocked: true) == nil)
        // Started from Terminal behind the switch, a running agent may restart: a restart never loads a job.
        #expect(ConnectFollowUp.next(jobs: stopped, running: true, launcher: .keep, blocked: true) == .ctl(.restart))
        #expect(ConnectFollowUp.next(jobs: stopped, running: false, launcher: .keep, blocked: false) == .ctl(.start))
        #expect(PairFollowUp.note(nil) == "After pairing, turn Mooring on in Login Items to start the agent.")
    }

    @Test func aBlockedPairingFinishesWithoutStartingTheAgent() async throws {
        let fake = try FakeWm("""
            case "$1" in
              status) cat "$DIR/status.json" ;;
              *) echo '{}' ;;
            esac
            """)
        var object = try ContractFiles.object("wm-status-v1.json")
        var jobs = object["jobs"] as! [String: [String: Any]]
        jobs["agent"]?["loaded"] = false
        jobs["agent"]?["running"] = false
        jobs["agent"]?["pid"] = NSNull()
        object["jobs"] = jobs
        try fake.answer(String(decoding: try ContractFiles.json(object), as: UTF8.self), as: "status.json")
        let client = WmClient(wm: fake.url, home: home, user: "owner", sshAuthSock: nil)
        let status = StatusStore(stateDir: state.url, client: client, isAlive: { _ in true })
        await status.refresh()
        let runner = ActionRunner(status: status)
        let pair = PairFlow(status: status, runner: runner, blocked: { true })
        #expect(pair.followUp == nil)
        #expect(!pair.followUpBlocked)

        let result = await pair.runFollowUp()

        #expect(!result.ok)
        #expect(result.message == "macOS blocks Mooring's background items: turn Mooring on in System Settings > "
            + "General > Login Items & Extensions")
        #expect(pair.followUpBlocked)
        #expect(!fake.calls().contains { $0.hasPrefix("ctl|") || $0.hasPrefix("install|") })
        #expect(runner.progress(for: .connection) == nil)
    }

    @Test func aNewInstallAfterPairingOrConnectingUsesThisCopysLauncherWhenEligible() async throws {
        let (status, runner, _) = try await status()
        let own = own

        let pair = PairFlow(status: status, runner: runner, launcher: { .use(own) })
        let join = JoinFlow(status: status, runner: runner, computerName: { "MacBook" }, launcher: { .use(own) })

        #expect(pair.followUp == .install(watchdog: true, launcher: .use(own)))
        #expect(join.followUp == .install(watchdog: true, launcher: .use(own)))
        #expect(PairFlow(status: status, runner: runner).followUp == .install(watchdog: true))
    }
}
