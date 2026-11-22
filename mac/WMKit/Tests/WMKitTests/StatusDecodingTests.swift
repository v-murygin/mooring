import Foundation
import Testing
import WMKit

struct StatusDecodingTests {
    private func decode<T: Decodable>(_ type: T.Type, _ data: Data) throws -> T {
        try ContractDecoder.make().decode(T.self, from: data)
    }

    @Test func everyContractFixtureDecodes() throws {
        var decoded: Set<String> = []
        func fixture<T: Decodable>(_ type: T.Type, _ name: String) throws -> T {
            decoded.insert(name)
            return try decode(T.self, ContractFiles.data(name))
        }

        let agent = try fixture(AgentStatus.self, "status-v1.json")
        #expect(agent.v == 1)
        #expect(agent.writtenAt == utc("2026-11-22T05:01:12Z"))
        #expect(agent.agentVersion == "0.5.0")
        #expect(agent.machineName == "MacBook")
        #expect(agent.core.lastOkAt == utc("2026-11-22T05:01:05Z"))
        #expect(agent.core.failingSince == nil)
        #expect(agent.panel.open)
        #expect(agent.sessions.map(\.id) == [42, 41])
        #expect(agent.sessions[0].waiting && !agent.sessions[1].alive)
        #expect(agent.sessionsLive == 1 && agent.sessionsWaiting == 1)
        let account = try #require(agent.accounts?.accounts.first)
        #expect(account.alias == "work")
        #expect(account.usage?.fiveHour?.pct == 40)
        #expect(account.usage?.sevenDay?.resetsAt == utc("2026-11-25T00:00:00Z"))
        #expect(account.loginExpiresAt == utc("2026-12-20T00:00:00Z"))
        #expect(agent.keepAwake?.when == .known(.sessions))
        #expect(agent.keepAwake?.power == .known(.ac))
        #expect(agent.keepAwake?.display == .known(.allow))
        #expect(agent.keepAwake?.reason == "1 live session, on power")

        let watchdog = try fixture(WatchdogStatus.self, "watchdog-v1.json")
        #expect(watchdog.agent.running == true && !watchdog.agent.crashloop)
        #expect(watchdog.agent.aliveAgeSeconds == 3)
        #expect(watchdog.lastAction?.actor == "owner")

        let wm = try fixture(WmStatus.self, "wm-status-v1.json")
        #expect(wm.wmVersion == "0.5.0")
        #expect(wm.jobs.agent.pid == 4321 && wm.jobs.watchdog.pid == 811)
        #expect(wm.jobs.agent.plistCurrent == true)
        #expect(!wm.fuse.tripped)
        #expect(wm.agent == agent)
        #expect(wm.watchdog == watchdog)
        #expect(wm.power?.displaySleepMinutes?.battery == 2)
        #expect(wm.power?.holders?.first?.name == "PixelDancer")
        #expect(wm.power?.sleepDisabled == false)
        #expect(wm.busy == nil)

        let noPlist = try fixture(WmStatus.self, "wm-status-noplist-v1.json")
        #expect(!noPlist.jobs.watchdog.plist && noPlist.jobs.watchdog.plistCurrent == nil)

        let unknown = try fixture(WmStatus.self, "wm-status-unknown-v1.json")
        for job in [unknown.jobs.agent, unknown.jobs.watchdog] {
            #expect(job.loaded == nil && job.running == nil && job.pid == nil && job.enabled == nil)
            #expect(job.plist && job.plistCurrent == true)
        }
        #expect(unknown.agent == agent && unknown.watchdog == watchdog)

        let doctor = try fixture(DoctorReport.self, "wm-doctor-v1.json")
        #expect(!doctor.ok)
        #expect(doctor.checks.first?.fix == .action(id: "repair", label: "Repair Install"))
        #expect(doctor.checks.first { $0.id == "paired" }?.fix == nil)
        #expect(doctor.checks.first { $0.id == "roots_protected" }?.severity == .known(.info))

        let ctl = try fixture(CtlAnswer.self, "wm-ctl-v1.json")
        #expect(ctl.action == "restart")

        let config = try fixture(ConfigAnswer.self, "wm-config-v1.json")
        #expect(config.config.roots.isEmpty)
        #expect(config.config.rootsEffective == ["/Users/owner"])
        #expect(config.config.keepAwake.when == .known(.sessions))

        let set = try fixture(ConfigSetAnswer.self, "wm-config-set-v1.json")
        #expect(set.key == "roots")
        #expect(set.value == .list(["/Users/owner/Development", "/Users/owner/Documents/code"]))
        #expect(set.applies == .known(.restart))
        #expect(set.warnings.count == 1)

        let tools = try fixture(ToolsReport.self, "wm-tools-v1.json")
        #expect(tools.tools.map(\.id) == ["claude", "cswap", "tmux", "uv", "git", "gh", "brew"])
        #expect(tools.busy?.action == "tools run")
        let kinds = Set(tools.tools.flatMap(\.actions).map(\.kind))
        #expect(kinds == [.known(.run), .known(.check), .known(.copy)])
        let ghInstall = try #require(tools.tools.first { $0.id == "gh" }?.actions.first)
        #expect(!ghInstall.runnable && ghInstall.unavailable == "needs Homebrew")

        let prepared = try fixture(PreparedCswap.self, "wm-tools-prepare-v1.json")
        #expect(prepared.accounts == 2)

        let pair = try fixture(PairAnswer.self, "wm-pair-v1.json")
        #expect(pair.machineId == 5 && pair.replacedMachineId == 3)

        decoded.insert("wm-failure-v1.json")
        let failure = WmOutcome.answer(try ContractFiles.data("wm-failure-v1.json"), exit: 4)
        #expect(failure.reply(CtlAnswer.self) == .failed(WmFailure(
            code: "busy", message: "Another tether action is running: restart since 05:01"
        )))

        decoded.insert("wm-tools-run-v1.jsonl")
        #expect(try ContractFiles.lines("wm-tools-run-v1.jsonl").count == 4)

        // The app shows every message verbatim, so it holds no model of the catalog.
        decoded.insert("wm-errors-v1.json")
        let catalog = try ContractFiles.object("wm-errors-v1.json")
        #expect(catalog["v"] as? Int == 1)
        #expect((catalog["codes"] as? [String: String])?["busy"] != nil)

        #expect(decoded == Set(try ContractFiles.names()))
    }

    @Test func unknownExtraKeysAreIgnored() throws {
        var object = try ContractFiles.object("status-v1.json")
        object["a_key_from_later"] = ["nested": [1, 2]]
        var core = object["core"] as! [String: Any]
        core["another"] = "value"
        object["core"] = core

        let plain = try decode(AgentStatus.self, ContractFiles.data("status-v1.json"))
        let extended = try decode(AgentStatus.self, ContractFiles.json(object))

        #expect(extended == plain)
    }

    @Test func aMissingOptionalIsNil() throws {
        var object = try ContractFiles.object("status-v1.json")
        object["machine_name"] = nil
        object["keep_awake"] = nil
        object["cswap_version"] = NSNull()

        let agent = try decode(AgentStatus.self, ContractFiles.json(object))

        #expect(agent.machineName == nil)
        #expect(agent.keepAwake == nil)
        #expect(agent.cswapVersion == nil)
        #expect(agent.sessionsLive == 1)
    }

    @Test func aNullUsageWindowKeepsTheRestOfTheFile() throws {
        var object = try ContractFiles.object("status-v1.json")
        var accounts = object["accounts"] as! [String: Any]
        var rows = accounts["accounts"] as! [[String: Any]]
        rows[0]["usage"] = ["fiveHour": NSNull(), "sevenDay": ["pct": NSNull(), "resetsAt": NSNull()]]
        rows.append(["number": NSNull(), "email": NSNull(), "alias": NSNull(), "active": true,
                     "usage": NSNull(), "login_expires_at": NSNull()])
        accounts["accounts"] = rows
        object["accounts"] = accounts

        let agent = try decode(AgentStatus.self, ContractFiles.json(object))
        let decoded = try #require(agent.accounts?.accounts)

        #expect(decoded[0].usage?.fiveHour == nil)
        #expect(decoded[0].usage?.sevenDay == UsageWindow(pct: nil, resetsAt: nil))
        #expect(decoded[1].usage == nil && decoded[1].active)
        #expect(agent.machineName == "MacBook")
    }

    @Test func aV2FileReportsANewerAgent() throws {
        let newer = Data(#"{"v": 2, "everything": "renamed"}"#.utf8)
        let current = try ContractFiles.data("status-v1.json")

        #expect(ContractDecoder.read(AgentStatus.self, from: newer) == .newer(version: 2))
        #expect(ContractDecoder.read(WatchdogStatus.self, from: newer) == .newer(version: 2))
        #expect(WmOutcome.answer(newer, exit: 0).reply(WmStatus.self) == .newerContract(2))
        guard case .value(let agent) = ContractDecoder.read(AgentStatus.self, from: current) else {
            Issue.record("status-v1.json did not read as a value")
            return
        }
        #expect(agent.pid == 4321)
        #expect(ContractVersion.supported == 1)
        #expect(ContractVersion.minAgent == SemVer(0, 5, 0))
    }

    @Test func aFileThatIsNotTheContractIsUnreadable() {
        let reading = ContractDecoder.read(AgentStatus.self, from: Data(#"{"v": 1, "pid": "x"}"#.utf8))
        guard case .unreadable = reading else {
            Issue.record("expected unreadable, got \(reading)")
            return
        }
    }

    @Test func toolRunLinesDecodeInOrder() throws {
        let events = try ContractFiles.lines("wm-tools-run-v1.jsonl").map {
            try decode(ToolRunEvent.self, $0)
        }

        #expect(events.count == 4)
        #expect(events[0] == .start(
            tool: "claude", action: "install",
            display: "curl -fsSL https://claude.ai/install.sh | bash",
            at: utc("2026-11-22T05:10:00Z")
        ))
        #expect(events[1] == .line("Setting up Claude Code..."))
        #expect(events[2] == .line("Downloading Claude Code..."))
        guard case .done(let done) = events[3] else {
            Issue.record("the last line is not done")
            return
        }
        #expect(!done.ok)
        #expect(done.exit == -15)
        #expect(done.seconds == 12.4)
        #expect(done.error == WmFailure(code: "cancelled", message: "Stopped by you"))
        #expect(done.tool?.id == "claude" && done.tool?.found == false)
        #expect(done.tool?.actions.first?.downloads == "https://claude.ai/install.sh")
    }

    @Test func aJobWithoutAPlistDecodes() throws {
        var object = try ContractFiles.object("wm-status-v1.json")
        var jobs = object["jobs"] as! [String: Any]
        jobs["watchdog"] = [
            "label": "com.murygin.workflow-murygin.watchdog", "plist": false, "plist_current": NSNull(),
            "loaded": false, "running": false, "pid": NSNull(), "enabled": true,
        ]
        object["jobs"] = jobs

        let reply = WmOutcome.answer(try ContractFiles.json(object), exit: 0).reply(WmStatus.self)

        guard case .ok(let status) = reply else {
            Issue.record("expected a status, got \(reply)")
            return
        }
        #expect(status.jobs.watchdog.plistCurrent == nil)
        #expect(!status.jobs.watchdog.plist && status.jobs.watchdog.pid == nil)
        #expect(status.jobs.agent.plistCurrent == true)
    }

    @Test func aWatchdogProbeLaunchdDidNotAnswerKeepsTheFile() throws {
        var object = try ContractFiles.object("watchdog-v1.json")
        var probe = object["agent"] as! [String: Any]
        for key in ["loaded", "running", "pid", "enabled"] { probe[key] = NSNull() }
        object["agent"] = probe

        let watchdog = try decode(WatchdogStatus.self, ContractFiles.json(object))

        #expect(watchdog.agent.loaded == nil && watchdog.agent.running == nil)
        #expect(watchdog.agent.pid == nil && watchdog.agent.enabled == nil)
        #expect(watchdog.agent.aliveAgeSeconds == 3 && watchdog.restartsLastHour == 0)
    }

    @Test func anUnknownKeepAwakeValueKeepsTheStatusFile() throws {
        var object = try ContractFiles.object("status-v1.json")
        var keepAwake = object["keep_awake"] as! [String: Any]
        keepAwake["when"] = "night"
        keepAwake["power"] = "solar"
        keepAwake["display"] = "dim"
        object["keep_awake"] = keepAwake

        let agent = try decode(AgentStatus.self, ContractFiles.json(object))

        #expect(agent.keepAwake?.when == .unknown("night"))
        #expect(agent.keepAwake?.when.value == nil && agent.keepAwake?.when.text == "night")
        #expect(agent.keepAwake?.power == .unknown("solar"))
        #expect(agent.keepAwake?.display == .unknown("dim"))
        #expect(agent.keepAwake?.active == true)
        #expect(agent.sessionsLive == 1)
    }

    @Test func unknownConfigValuesKeepTheAnswers() throws {
        var config = try ContractFiles.object("wm-config-v1.json")
        var values = config["config"] as! [String: Any]
        values["keep_awake"] = ["when": "night", "power": "ac", "display": "allow"]
        config["config"] = values
        var set = try ContractFiles.object("wm-config-set-v1.json")
        set["applies"] = "reboot"
        set["value"] = true

        let answer = try decode(ConfigAnswer.self, ContractFiles.json(config))
        let setAnswer = try decode(ConfigSetAnswer.self, ContractFiles.json(set))

        #expect(answer.config.keepAwake.when == .unknown("night"))
        #expect(answer.config.keepAwake.power == .known(.ac))
        #expect(setAnswer.applies == .unknown("reboot"))
        #expect(setAnswer.value == .other)
        #expect(setAnswer.warnings.count == 1)
    }

    @Test func anUnknownSeverityReadsAsInfoAndAnUnknownFixShowsNoButton() throws {
        var doctor = try ContractFiles.object("wm-doctor-v1.json")
        var checks = doctor["checks"] as! [[String: Any]]
        checks[0]["severity"] = "notice"
        let running = try #require(checks.firstIndex { $0["id"] as? String == "agent_running" })
        checks[running]["fix"] = ["kind": "link", "action": NSNull(), "label": "Open", "text": NSNull()]
        doctor["checks"] = checks

        let report = try decode(DoctorReport.self, ContractFiles.json(doctor))

        #expect(report.checks.count == checks.count)
        #expect(report.checks[0].severity == .unknown("notice"))
        #expect(report.checks[0].level == .info)
        #expect(report.checks[running].fix == nil)
        #expect(report.checks[running].level == .error)
    }

    @Test func anUnknownActionKindKeepsTheToolsReportAndTheDoneLine() throws {
        var tools = try ContractFiles.object("wm-tools-v1.json")
        var rows = tools["tools"] as! [[String: Any]]
        var actions = rows[0]["actions"] as! [[String: Any]]
        actions[0]["kind"] = "link"
        rows[0]["actions"] = actions
        tools["tools"] = rows
        var done = try JSONSerialization.jsonObject(
            with: try #require(ContractFiles.lines("wm-tools-run-v1.jsonl").last)
        ) as! [String: Any]
        done["tool"] = rows[0]

        let report = try decode(ToolsReport.self, ContractFiles.json(tools))
        let event = try decode(ToolRunEvent.self, ContractFiles.json(done))

        #expect(report.tools[0].actions[0].kind == .unknown("link"))
        #expect(report.tools[0].actions[1].kind == .known(.copy))
        #expect(report.tools.count == 7)
        guard case .done(let line) = event else {
            Issue.record("expected the done line, got \(event)")
            return
        }
        #expect(line.tool?.actions.first?.kind == .unknown("link"))
    }
}
