import Foundation
import Testing
import WMKit

struct MenuHeaderTests {
    static let now = utc("2026-11-22T15:43:00Z")
    static let newYork = TimeZone(identifier: "America/New_York")!

    private static func agent(_ change: (inout [String: Any]) -> Void = { _ in }) throws -> AgentStatus {
        try ContractFiles.decode(AgentStatus.self, "status-v1.json", change)
    }

    private static func line(
        _ state: MenuState, _ agent: AgentStatus?, ctl: CtlAction? = nil
    ) -> String {
        MenuHeader.line(state: state, agent: agent, ctl: ctl, now: now, timeZone: newYork, runState: .on)
    }

    private static func sessions(_ live: Int, waiting: Int) -> (inout [String: Any]) -> Void {
        { object in
            object["sessions_live"] = live
            object["sessions_waiting"] = waiting
        }
    }

    private static func core(
        _ change: @escaping (inout [String: Any]) -> Void
    ) -> (inout [String: Any]) -> Void {
        { object in
            var core = object["core"] as! [String: Any]
            change(&core)
            object["core"] = core
        }
    }

    @Test func onlineCountsSessionsAndTheOnesThatWait() throws {
        #expect(Self.line(.waiting(1), try Self.agent(Self.sessions(2, waiting: 1)))
            == "Online - 2 sessions, 1 waits for you")
        #expect(Self.line(.waiting(2), try Self.agent(Self.sessions(3, waiting: 2)))
            == "Online - 3 sessions, 2 wait for you")
        #expect(Self.line(.active(1), try Self.agent(Self.sessions(1, waiting: 0))) == "Online - 1 session")
        #expect(Self.line(.idle, try Self.agent(Self.sessions(0, waiting: 0))) == "Online - no sessions")
    }

    @Test func aNotRunningAgentWhileLaunchdDidNotAnswerIsUnknown() {
        let line = MenuHeader.line(
            state: .problem(.agentNotRunning), agent: nil, ctl: nil, now: Self.now, runState: .unknown
        )

        #expect(line == "Agent state unknown")
        #expect(MenuHeader.line(state: .stopped, agent: nil, ctl: nil, now: Self.now, runState: .unknown)
            == "Agent state unknown")
        #expect(MenuHeader.line(state: .problem(.agentNotRunning), agent: nil, ctl: nil, now: Self.now, runState: .on)
            == "Agent not running")
    }

    @Test func offlineNamesTheServerAndSinceWhen() throws {
        let agent = try Self.agent(Self.core {
            $0["failing_since"] = "2026-11-22T15:42:10Z"
            $0["reason"] = "unreachable"
        })

        #expect(Self.line(.disconnected, agent) == "Offline: cannot reach agents.murygin.app since 10:42")
    }

    @Test func offlineAfterARefusedTokenSaysSo() throws {
        let agent = try Self.agent(Self.core {
            $0["failing_since"] = "2026-11-22T15:42:10Z"
            $0["reason"] = "refused"
        })

        #expect(Self.line(.disconnected, agent) == "Offline: the server refused this Mac's token")
    }

    @Test func agentStopped() throws {
        #expect(Self.line(.stopped, nil) == "Agent stopped")
    }

    @Test func notPaired() throws {
        #expect(Self.line(.problem(.notPaired), try Self.agent()) == "Not paired")
    }

    @Test func everyProblemHasItsOwnLine() {
        let lines = MenuProblem.allCases.map { Self.line(.problem($0), nil) }

        #expect(Set(lines).count == MenuProblem.allCases.count)
        #expect(!lines.contains { $0.hasPrefix("Online") })
    }

    @Test func aCtlOnItsWaySaysWhatRuns() throws {
        #expect(Self.line(.idle, try Self.agent(), ctl: .restart) == "Restarting the agent…")
        #expect(Self.line(.stopped, nil, ctl: .start) == "Starting the agent…")
        #expect(Self.line(.idle, nil, ctl: .stop) == "Stopping the agent…")
    }

    @Test func withoutAFreshFileItWaitsForTheAgent() {
        #expect(Self.line(.idle, nil) == "Waiting for the agent")
    }

    @Test func theTitleIsTheMachineNameOrThisMac() throws {
        #expect(MenuHeader.title(agent: try Self.agent()) == "MacBook")
        #expect(MenuHeader.title(agent: try Self.agent { $0["machine_name"] = NSNull() }) == "This Mac")
        #expect(MenuHeader.title(agent: nil) == "This Mac")
    }

    @Test func theServerLineSaysTheLastHeartbeatOrTheFailure() throws {
        let ok = try Self.agent(Self.core { $0["last_ok_at"] = "2026-11-22T15:42:53Z" })
        let failing = try Self.agent(Self.core {
            $0["failing_since"] = "2026-11-22T15:42:10Z"
            $0["reason"] = "http_502"
        })

        #expect(MenuHeader.server(ok.core, now: Self.now, timeZone: Self.newYork)
            == "Server: last heartbeat 7 s ago")
        #expect(MenuHeader.server(failing.core, now: Self.now, timeZone: Self.newYork)
            == "Server: HTTP 502 since 10:42")
    }

    @Test func thePanelLineSaysOpenOrReconnecting() throws {
        let open = try Self.agent()
        let closed = try Self.agent {
            $0["panel"] = ["open": false, "since": "2026-11-22T15:40:00Z", "last_error": "ConnectionClosed"]
        }

        #expect(MenuHeader.panel(open.panel, now: Self.now, timeZone: Self.newYork) == "Panel link: open")
        #expect(MenuHeader.panel(closed.panel, now: Self.now, timeZone: Self.newYork)
            == "Panel link: reconnecting since 10:40")
    }

    @Test func keepAwakeSaysWhatTheAgentDoes() throws {
        func keepAwake(_ when: String, active: Bool, reason: String?) throws -> KeepAwakeState {
            try Self.agent {
                $0["keep_awake"] = [
                    "when": when, "power": "ac", "display": "allow", "active": active,
                    "since": NSNull(), "pid": NSNull(), "reason": reason ?? NSNull(),
                ] as [String: Any]
            }.keepAwake!
        }

        #expect(MenuHeader.keepAwake(try keepAwake(
            "sessions", active: true, reason: "1 live session, on power"
        )) == "Keeping the Mac awake - 1 live session, on power")
        #expect(MenuHeader.keepAwake(try keepAwake(
            "sessions", active: false, reason: "off: on battery (set to power adapter only)"
        )) == "Not keeping awake - on battery (set to power adapter only)")
        #expect(MenuHeader.keepAwake(try keepAwake("off", active: false, reason: "off: setting is Off"))
            == "Keep awake is off")
        #expect(MenuHeader.keepAwake(try keepAwake(
            "always", active: false, reason: "failed: caffeinate not found"
        )) == "Keep awake failed: caffeinate not found")
    }
}
