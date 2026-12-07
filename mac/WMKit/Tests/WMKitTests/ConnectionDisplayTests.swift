import Foundation
import Testing
import WMKit

struct ConnectionDisplayTests {
    private let now = utc("2026-11-22T05:01:12Z")
    private let utcZone = TimeZone(identifier: "UTC")!

    private func agent(core: [String: Any]? = nil, panel: [String: Any]? = nil) throws -> AgentStatus {
        var object = try ContractFiles.object("status-v1.json")
        if let core { object["core"] = core }
        if let panel { object["panel"] = panel }
        return try ContractDecoder.make().decode(AgentStatus.self, from: try ContractFiles.json(object))
    }

    private func wm(paired: Bool = true) throws -> WmStatus {
        var object = try ContractFiles.object("wm-status-v1.json")
        object["paired"] = paired
        if !paired {
            object["server"] = NSNull()
            object["machine_id"] = NSNull()
        }
        return try ContractDecoder.make().decode(WmStatus.self, from: try ContractFiles.json(object))
    }

    private func display(
        wm: WmStatus?, agent: AgentStatus?, file: AgentFileState = .fresh
    ) -> ConnectionDisplay {
        ConnectionDisplay.evaluate(wm: wm, agent: agent, agentFile: file, now: now, timeZone: utcZone)
    }

    @Test func aHealthyAgentShowsItsLastHeartbeatAndAnOpenLink() throws {
        let shown = display(wm: try wm(), agent: try agent())

        #expect(shown.server == "https://agents.murygin.app")
        #expect(shown.machineId == 3)
        #expect(shown.paired == true)
        #expect(shown.heartbeat == StatusLine(tone: .ok, text: "Last heartbeat 7 s ago"))
        #expect(shown.panelLink == StatusLine(tone: .ok, text: "Open since 04:59"))
        #expect(shown.summary == StatusLine(tone: .ok, text: "Online"))
        #expect(shown.machineURL?.absoluteString == "https://agents.murygin.app/machines?machine=3")
        #expect(shown.panelURL?.absoluteString == "https://agents.murygin.app/")
        #expect(!shown.refused)
    }

    @Test func aFailingHeartbeatSaysSinceWhenWhyAndTheDetail() throws {
        let failing = try agent(
            core: ["last_ok_at": "2026-11-22T04:40:00Z", "failing_since": "2026-11-22T04:42:00Z",
                   "reason": "unreachable", "detail": "ConnectError: timed out"],
            panel: ["open": false, "since": "2026-11-22T04:41:00Z", "last_error": "TimeoutError"]
        )

        let shown = display(wm: try wm(), agent: failing)

        #expect(shown.heartbeat
            == StatusLine(tone: .problem, text: "Failing since 04:42: unreachable, ConnectError: timed out"))
        #expect(shown.panelLink
            == StatusLine(tone: .warning, text: "Reconnecting since 04:41 (TimeoutError)"))
        // The heartbeat comes first: without it the panel shows this Mac offline.
        #expect(shown.summary
            == StatusLine(tone: .problem, text: "Server: Failing since 04:42: unreachable, ConnectError: timed out"))
    }

    @Test func aLinkThatReconnectsUnderAGoodHeartbeatIsTheSummary() throws {
        let shown = display(wm: try wm(), agent: try agent(
            panel: ["open": false, "since": "2026-11-22T04:41:00Z", "last_error": NSNull()]
        ))

        #expect(shown.summary == StatusLine(tone: .warning, text: "Panel link: Reconnecting since 04:41"))
    }

    @Test func aRefusedTokenIsCalledOut() throws {
        let refused = try agent(core: [
            "last_ok_at": NSNull(), "failing_since": "2026-11-22T04:42:00Z",
            "reason": "refused", "detail": NSNull(),
        ])

        let shown = display(wm: try wm(), agent: refused)

        #expect(shown.refused)
        #expect(shown.heartbeat.text == "Failing since 04:42: refused")
    }

    @Test func withoutAFreshReadingTheLinksAreUnknownNotDown() throws {
        let stopped = display(wm: try wm(), agent: nil, file: .stopped)
        let stale = display(wm: try wm(), agent: try agent(), file: .stale(seconds: 45))

        #expect(stopped.heartbeat == StatusLine(tone: .unknown, text: "Not known - the agent is not running"))
        #expect(stopped.panelLink.tone == .unknown)
        #expect(stale.heartbeat
            == StatusLine(tone: .unknown, text: "Not known - the agent's last reading is 45 s old"))
    }

    @Test func aMacThatIsNotPairedHasNoServer() throws {
        let shown = display(wm: try wm(paired: false), agent: nil, file: .stopped)

        #expect(shown.paired == false)
        #expect(shown.server == nil)
        #expect(shown.machineURL == nil)
        #expect(shown.heartbeat == StatusLine(tone: .unknown, text: "Not paired"))
    }

    @Test func withoutWmTheAgentsOwnFileNamesTheServer() throws {
        let shown = display(wm: nil, agent: try agent())

        #expect(shown.paired == nil)
        #expect(shown.server == "https://agents.murygin.app")
        #expect(shown.machineName == "MacBook")
    }

    @Test func anAgentWithoutTheJsonCommandsIsNotCalledStopped() {
        let shown = ConnectionDisplay.evaluate(
            wm: nil, agent: nil, agentFile: .stopped, availability: .preContract, now: now, timeZone: utcZone
        )

        #expect(shown.heartbeat == StatusLine(tone: .unknown, text: "Not known - this agent does not report it"))
        #expect(shown.panelLink == shown.heartbeat)
    }

}
