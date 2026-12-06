import Foundation
import Testing
import WMKit

struct DoctorRowsTests {
    static func report(_ checks: [[String: Any]]) throws -> DoctorReport {
        let data = try ContractFiles.json(["v": 1, "ok": true, "checks": checks])
        return try ContractDecoder.make().decode(DoctorReport.self, from: data)
    }

    static func check(_ id: String, ok: Bool, _ severity: String, detail: String? = nil) -> [String: Any] {
        ["id": id, "ok": ok, "severity": severity, "title": id, "detail": detail ?? NSNull(), "fix": NSNull()]
    }

    @Test func failingChecksComeFirstErrorsThenWarningsThenInfo() throws {
        let rows = DoctorRows(try Self.report([
            Self.check("pass1", ok: true, "error"),
            Self.check("info1", ok: false, "info"),
            Self.check("warn1", ok: false, "warn"),
            Self.check("error1", ok: false, "error"),
            Self.check("pass2", ok: true, "warn"),
            Self.check("error2", ok: false, "error"),
        ]))
        #expect(rows.problems.map(\.id) == ["error1", "error2", "warn1", "info1"])
        #expect(rows.passed.map(\.id) == ["pass1", "pass2"])
        #expect(rows.unknown.isEmpty)
    }

    @Test func aCheckLaunchdDidNotAnswerIsUnknownNotPassed() throws {
        let rows = DoctorRows(try Self.report([
            Self.check("agent_loaded", ok: true, "error", detail: "Unknown: launchctl did not answer in time"),
            Self.check("paired", ok: true, "error", detail: "Machine 3"),
        ]))
        #expect(rows.unknown.map(\.id) == ["agent_loaded"])
        #expect(rows.passed.map(\.id) == ["paired"])
        #expect(DoctorRows.status(of: rows.unknown[0]) == .unknown)
        #expect(DoctorRows.status(of: rows.passed[0]) == .passed)
    }

    @Test func theSummaryCountsProblemsByLevel() throws {
        let failing = DoctorRows(try ContractDecoder.make().decode(
            DoctorReport.self, from: ContractFiles.data("wm-doctor-v1.json")
        ))
        #expect(failing.summary == "2 problems, 4 warnings, 1 unknown")
        let healthy = DoctorRows(try Self.report([Self.check("paired", ok: true, "error")]))
        #expect(healthy.summary == "All checks passed")
        let unknown = DoctorRows(try Self.report([
            Self.check("agent_loaded", ok: true, "error", detail: "Unknown: launchctl did not answer in time"),
        ]))
        #expect(unknown.summary == "No problems found, 1 unknown")
    }

    @Test(arguments: [
        ("start", "agent_loaded", DoctorFixTarget.ctl(.start)),
        ("restart", "agent_running", .ctl(.restart)),
        ("pair", "paired", .open(.connection, .pairAgain)),
        ("tool:tmux", "tool_tmux", .open(.tools, .runTool(id: "tmux", action: "install"))),
        ("tool:uv:update", "tool_uv", .open(.tools, .runTool(id: "uv", action: "update"))),
        ("tool:hermes", "tool_hermes", .open(.agents, .runTool(id: "hermes", action: "install"))),
        ("tool:hermes:update", "agent_version_hermes", .open(.agents, .runTool(id: "hermes", action: "update"))),
        ("tool:codex", "tool_codex", .open(.agents, .runTool(id: "codex", action: "install"))),
        ("tool:claude:update", "agent_version_claude", .open(.agents, .runTool(id: "claude", action: "update"))),
        ("open_settings:agents:codex", "codex_homes", .open(.agents, .showAgent("codex"))),
        ("open_settings:agents", "x", .open(.agents, nil)),
        ("tool:cswap:update", "x", .open(.agents, .runTool(id: "cswap", action: "update"))),
        ("open_settings:agent", "roots", .open(.agent, nil)),
    ])
    func eachFixGoesToItsAction(id: String, check: String, target: DoctorFixTarget) {
        #expect(DoctorRows.target(forFix: id, check: check) == target)
    }

    /// The Agent tab owns both, and asks before installing the watchdog, as it does there.
    @Test func repairAndInstallWatchdogGoToTheAgentTab() {
        #expect(DoctorRows.target(forFix: "repair", check: "wm_path") == .open(.agent, .repair))
        #expect(DoctorRows.target(forFix: "install_watchdog", check: "watchdog") == .open(.agent, .installWatchdog))
    }

    /// The agent gives both cswap rows the same fix id: the missing tool installs it, the reads
    /// check access.
    @Test func installCswapInstallsAndCheckCswapAccessChecks() {
        #expect(DoctorRows.target(forFix: "tool:cswap", check: "tool_cswap")
            == .open(.agents, .runTool(id: "cswap", action: "install")))
        #expect(DoctorRows.target(forFix: "tool:cswap", check: "cswap_reads") == .open(.agents, .checkCswap))
    }

    @Test func aFixThatAsksFirstEndsInAnEllipsis() {
        #expect(DoctorRows.buttonTitle("Pair Again", target: .open(.connection, .pairAgain), restartAsks: false)
            == "Pair Again…")
        #expect(DoctorRows.buttonTitle("Install Watchdog", target: .open(.agent, .installWatchdog), restartAsks: false)
            == "Install Watchdog…")
        #expect(DoctorRows.buttonTitle(
            "Install cswap", target: .open(.agents, .runTool(id: "cswap", action: "install")), restartAsks: false
        ) == "Install cswap…")
        #expect(DoctorRows.buttonTitle("Restart Agent", target: .ctl(.restart), restartAsks: true) == "Restart Agent…")
        #expect(DoctorRows.buttonTitle("Restart Agent", target: .ctl(.restart), restartAsks: false) == "Restart Agent")
        #expect(DoctorRows.buttonTitle("Repair Install", target: .open(.agent, .repair), restartAsks: true)
            == "Repair Install")
        #expect(DoctorRows.buttonTitle("Check cswap Access", target: .open(.agents, .checkCswap), restartAsks: true)
            == "Check cswap Access")
    }

    @Test func signinFixOpensTerminalFile() throws {
        #expect(DoctorRows.target(forFix: "signin:agy:1", check: "signed_in_agy") == .signIn(agent: "agy", id: 1))
        #expect(DoctorRows.target(forFix: "signin:codex:2", check: "codex_signed_in") == .signIn(agent: "codex", id: 2))
        #expect(DoctorRows.buttonTitle("Sign In", target: .signIn(agent: "agy", id: 1), restartAsks: true) == "Sign In")
        let report = try ContractDecoder.make().decode(DoctorReport.self, from: ContractFiles.data("wm-doctor-v1.json"))
        let fixes = report.checks.compactMap { check -> DoctorFixTarget? in
            guard case .action(let id, _)? = check.fix else { return nil }
            return DoctorRows.target(forFix: id, check: check.id)
        }
        #expect(fixes.contains(.signIn(agent: "codex", id: 2)))
        #expect(fixes.contains(.open(.agents, .runTool(id: "hermes", action: "update"))))
        for bad in ["signin:", "signin:agy", "signin::1", "signin:agy:0", "signin:agy:-1", "signin:agy:x",
                    "signin:agy:1:2", "tool:hermes:remove", "tool::update"] {
            #expect(DoctorRows.target(forFix: bad, check: "x") == nil, "\(bad)")
        }
    }

    @Test func anUnknownFixHasNoButton() {
        #expect(DoctorRows.target(forFix: "teleport", check: "x") == nil)
        #expect(DoctorRows.target(forFix: "open_settings:nowhere", check: "x") == nil)
        #expect(DoctorRows.target(forFix: "open_settings:accounts", check: "x") == nil)
        #expect(DoctorRows.target(forFix: "tool:", check: "x") == nil)
    }
}
