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
