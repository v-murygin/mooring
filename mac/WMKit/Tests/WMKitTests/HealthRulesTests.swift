import Foundation
import Testing
import WMKit

struct HealthRulesTests {
    static let now = utc("2026-11-22T05:01:14Z")

    /// The contract's `wm status` example, which carries `status.json` and `watchdog.json`,
    /// with `change` applied to its JSON first.
    static func raw(
        at now: Date = HealthRulesTests.now,
        noAgentFile: Bool = false,
        noWatchdogFile: Bool = false,
        _ change: (inout [String: Any]) -> Void = { _ in }
    ) throws -> Set<HealthCondition> {
        var object = try ContractFiles.object("wm-status-v1.json")
        change(&object)
        let wm = try ContractDecoder.make().decode(WmStatus.self, from: ContractFiles.json(object))
        return HealthRules.raw(
            wm: wm,
            agent: noAgentFile ? nil : wm.agent,
            watchdog: noWatchdogFile ? nil : wm.watchdog,
            now: now
        )
    }

    static func job(_ name: String, _ object: inout [String: Any], _ change: (inout [String: Any]) -> Void) {
        var jobs = object["jobs"] as! [String: Any]
        var job = jobs[name] as! [String: Any]
        change(&job)
        jobs[name] = job
        object["jobs"] = jobs
    }

    static func agentFile(_ object: inout [String: Any], _ change: (inout [String: Any]) -> Void) {
        var agent = object["agent"] as! [String: Any]
        change(&agent)
        object["agent"] = agent
    }

    static func core(_ object: inout [String: Any], _ change: (inout [String: Any]) -> Void) {
        agentFile(&object) {
            var core = $0["core"] as! [String: Any]
            change(&core)
            $0["core"] = core
        }
    }

    static func watchdogFile(_ object: inout [String: Any], _ change: (inout [String: Any]) -> Void) {
        var watchdog = object["watchdog"] as! [String: Any]
        change(&watchdog)
        object["watchdog"] = watchdog
    }

    @Test func aHealthyAgentRaisesNothing() throws {
        #expect(try Self.raw() == [])
    }

    @Test func anEnabledJobThatIsNotLoadedIsAgentDown() throws {
        let raw = try Self.raw {
            Self.job("agent", &$0) {
                $0["loaded"] = false
                $0["running"] = false
                $0["pid"] = NSNull()
            }
        }
        #expect(raw == [.agentDown])
    }

    @Test func aLoadedJobWithNoProcessIsAgentDown() throws {
        let raw = try Self.raw {
            Self.job("agent", &$0) {
                $0["running"] = false
                $0["pid"] = NSNull()
            }
        }
        #expect(raw == [.agentDown])
    }

    @Test func aStatusFileOlderThan90sWhileTheJobRunsIsAgentDown() throws {
        let written = utc("2026-11-22T05:01:12Z")
        func raw(_ seconds: TimeInterval) throws -> Set<HealthCondition> {
            try Self.raw(at: written.addingTimeInterval(seconds)) {
                Self.watchdogFile(&$0) { $0["written_at"] = "2026-11-22T05:02:40Z" }
            }
        }
        #expect(try raw(90) == [])
        #expect(try raw(91) == [.agentDown])
    }

    @Test func aJobTheOwnerDisabledIsNeverAgentDown() throws {
        let raw = try Self.raw(at: Self.now.addingTimeInterval(3600)) {
            Self.job("agent", &$0) {
                $0["enabled"] = false
                $0["loaded"] = false
                $0["running"] = false
                $0["pid"] = NSNull()
            }
        }
        #expect(!raw.contains(.agentDown))
    }

    @Test func aJobLaunchdDidNotDescribeIsNotAgentDown() throws {
        let raw = try Self.raw {
            Self.job("agent", &$0) {
                for key in ["loaded", "running", "pid", "enabled"] { $0[key] = NSNull() }
            }
        }
        #expect(raw == [])
    }

    @Test func aTrippedFuseRaisesTheFuseNotAgentDown() throws {
        let raw = try Self.raw {
            $0["fuse"] = ["tripped": true, "since": "2026-11-22T05:00:00Z", "note": "5 crashes in 10 min"]
            Self.job("agent", &$0) {
                $0["running"] = false
                $0["pid"] = NSNull()
            }
        }
        #expect(raw == [.fuse])
    }

    @Test func theWatchdogsCrashloopReadingIsTheFuseToo() throws {
        let raw = try Self.raw {
            Self.watchdogFile(&$0) {
                var agent = $0["agent"] as! [String: Any]
                agent["crashloop"] = true
                $0["agent"] = agent
            }
        }
        #expect(raw.contains(.fuse))
    }

    @Test func coreFailingForFiveMinutesIsUnreachable() throws {
        func raw(failingFor seconds: TimeInterval) throws -> Set<HealthCondition> {
            try Self.raw {
                Self.core(&$0) {
                    $0["failing_since"] = ISO8601DateFormatter().string(from: Self.now.addingTimeInterval(-seconds))
                    $0["reason"] = "unreachable"
                    $0["detail"] = "ConnectError: timed out"
                }
            }
        }
        #expect(try raw(failingFor: 299) == [])
        #expect(try raw(failingFor: 300) == [.coreUnreachable])
    }

    @Test func aRefusedTokenIsTokenRefusedNotUnreachable() throws {
        let raw = try Self.raw {
            Self.core(&$0) {
                $0["failing_since"] = "2026-11-22T04:00:00Z"
                $0["reason"] = "refused"
                $0["detail"] = "401 Unauthorized"
            }
        }
        #expect(raw == [.tokenRefused])
    }

    @Test func aStaleStatusFileSaysNothingAboutTheServer() throws {
        let raw = try Self.raw(at: utc("2026-11-22T05:10:00Z")) {
            Self.core(&$0) {
                $0["failing_since"] = "2026-11-22T04:00:00Z"
                $0["reason"] = "refused"
            }
            Self.watchdogFile(&$0) { $0["written_at"] = "2026-11-22T05:09:59Z" }
        }
        #expect(raw == [.agentDown])
    }

    @Test func aWatchdogThatGaveUpRaisesItsOwnCondition() throws {
        let raw = try Self.raw { Self.watchdogFile(&$0) { $0["gave_up"] = true } }
        #expect(raw == [.watchdogGaveUp])
    }

    @Test func anEnabledWatchdogWithNoProcessIsDown() throws {
        let raw = try Self.raw {
            Self.job("watchdog", &$0) {
                $0["running"] = false
                $0["pid"] = NSNull()
            }
        }
        #expect(raw == [.watchdogDown])
    }

    @Test func aWatchdogFileOlderThan60sIsDown() throws {
        let written = utc("2026-11-22T05:01:10Z")
        let fresh = try Self.raw(at: written.addingTimeInterval(60)) {
            Self.agentFile(&$0) { $0["written_at"] = "2026-11-22T05:02:10Z" }
        }
        let stale = try Self.raw(at: written.addingTimeInterval(61)) {
            Self.agentFile(&$0) { $0["written_at"] = "2026-11-22T05:02:11Z" }
        }
        #expect(fresh == [])
        #expect(stale == [.watchdogDown])
    }

    @Test func aStaleWatchdogFileWithAnUnknownJobIsNotDown() throws {
        let raw = try Self.raw(at: utc("2026-11-22T05:02:40Z")) {
            Self.agentFile(&$0) { $0["written_at"] = "2026-11-22T05:02:40Z" }
            Self.job("watchdog", &$0) {
                for key in ["loaded", "running", "pid"] { $0[key] = NSNull() }
            }
        }
        #expect(raw == [])
    }

    /// A watchdog that died with gave_up or crashloop in its last file: watchdog_down says it,
    /// and the agent's own state counts again.
    @Test func aStaleWatchdogFileNoLongerRaisesTheFuseOrGaveUp() throws {
        let raw = try Self.raw(at: utc("2026-11-22T05:02:40Z")) {
            Self.agentFile(&$0) { $0["written_at"] = "2026-11-22T05:02:40Z" }
            Self.watchdogFile(&$0) {
                $0["gave_up"] = true
                var agent = $0["agent"] as! [String: Any]
                agent["crashloop"] = true
                $0["agent"] = agent
            }
            Self.job("agent", &$0) {
                $0["running"] = false
                $0["pid"] = NSNull()
            }
        }
        #expect(raw == [.agentDown, .watchdogDown])
    }

    @Test func aRunningWatchdogWithoutAPidIsNotDown() throws {
        let raw = try Self.raw {
            Self.job("watchdog", &$0) { $0["pid"] = NSNull() }
        }
        #expect(raw == [])
    }

    @Test func aWatchdogWithNoPlistOrDisabledIsNotDown() throws {
        let missing = try Self.raw(noWatchdogFile: true) {
            Self.job("watchdog", &$0) {
                $0["plist"] = false
                $0["loaded"] = false
                $0["running"] = false
                $0["pid"] = NSNull()
            }
        }
        let disabled = try Self.raw {
            Self.job("watchdog", &$0) {
                $0["enabled"] = false
                $0["running"] = false
                $0["pid"] = NSNull()
            }
        }
        #expect(missing == [])
        #expect(disabled == [])
    }

    @Test func noWmStatusRaisesNothing() {
        #expect(HealthRules.raw(wm: nil, agent: nil, watchdog: nil, now: Self.now) == [])
    }

    @Test func theFactsCarryTheMachineTheServerAndTheNote() throws {
        var object = try ContractFiles.object("wm-status-v1.json")
        object["fuse"] = ["tripped": true, "since": NSNull(), "note": "line one\nline two"]
        Self.core(&object) {
            $0["failing_since"] = "2026-11-22T04:50:00Z"
            $0["reason"] = "unreachable"
            $0["detail"] = "ConnectError: timed out"
        }
        let wm = try ContractDecoder.make().decode(WmStatus.self, from: ContractFiles.json(object))
        let facts = HealthRules.facts(wm: wm, agent: wm.agent)
        #expect(facts.machineName == "MacBook")
        #expect(facts.serverHost == "agents.murygin.app")
        #expect(facts.coreDetail == "ConnectError: timed out")
        #expect(facts.coreFailingSince == utc("2026-11-22T04:50:00Z"))
        #expect(facts.fuseNote == "line one\nline two")
    }

    @Test func aRunningJobWithoutAStatusFileIsAgentDownAfter90s() throws {
        var object = try ContractFiles.object("wm-status-v1.json")
        object["agent"] = NSNull()
        let wm = try ContractDecoder.make().decode(WmStatus.self, from: ContractFiles.json(object))
        func raw(_ missing: TimeInterval?) -> Set<HealthCondition> {
            HealthRules.raw(
                wm: wm, agent: nil, watchdog: nil, now: Self.now,
                fileMissingSince: missing.map { Self.now.addingTimeInterval(-$0) }
            )
        }
        #expect(!raw(nil).contains(.agentDown))
        #expect(!raw(90).contains(.agentDown))
        #expect(raw(91).contains(.agentDown))
    }
}
