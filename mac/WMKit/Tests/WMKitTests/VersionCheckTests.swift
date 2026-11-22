import Testing
import WMKit

struct VersionCheckTests {
    private let app = SemVer(0, 5, 0)

    @Test func sameVersionIsQuiet() {
        let verdict = VersionCheck.verdict(
            app: app, running: SemVer(0, 5, 0), onDisk: SemVer(0, 5, 0), availability: .ready
        )
        #expect(verdict == .same)
        #expect(verdict.message(app: app, running: SemVer(0, 5, 0), onDisk: SemVer(0, 5, 0)) == nil)
    }

    @Test func nothingToCompareIsQuiet() {
        #expect(VersionCheck.verdict(app: app, running: nil, onDisk: nil, availability: .missing) == .same)
        #expect(VersionCheck.verdict(app: app, running: nil, onDisk: nil, availability: .unknown) == .same)
    }

    @Test func aPreContractAgentPointsToThePanelAndHasNoUpdateButton() {
        let verdict = VersionCheck.verdict(app: app, running: nil, onDisk: nil, availability: .preContract)
        #expect(verdict == .agentOlder(target: app, preContract: true))
        #expect(verdict.updateAgentTitle == nil)
        #expect(
            verdict.message(app: app, running: nil, onDisk: nil)
                == "This agent is older than the app and has no JSON commands - update it from the panel's Watchdog section"
        )
    }

    @Test func anOlderAgentWithTheJsonCommandsHasTheUpdateButton() {
        #expect(VersionVerdict.agentOlder(target: SemVer(0, 6, 0), preContract: false).updateAgentTitle == "Update Agent")
        #expect(VersionVerdict.same.updateAgentTitle == nil)
        #expect(VersionVerdict.appOlder(agent: SemVer(0, 6, 0)).updateAgentTitle == nil)
    }

    @Test func anOlder05AgentOffersWmCtlUpdate() {
        let app = SemVer(0, 6, 0)
        let verdict = VersionCheck.verdict(
            app: app, running: SemVer(0, 5, 0), onDisk: SemVer(0, 5, 0), availability: .ready
        )
        #expect(verdict == .agentOlder(target: app, preContract: false))
        #expect(
            verdict.message(app: app, running: SemVer(0, 5, 0), onDisk: SemVer(0, 5, 0))
                == "Agent 0.5.0 is older than this app (0.6.0)"
        )
    }

    @Test func anOlderRunningAgentWithANewWmOnDiskStillCounts() {
        let verdict = VersionCheck.verdict(
            app: app, running: SemVer(0, 4, 9), onDisk: SemVer(0, 5, 0), availability: .ready
        )
        #expect(verdict == .agentOlder(target: app, preContract: false))
    }

    @Test func aNewerAgentSaysTheAppIsOlder() {
        let verdict = VersionCheck.verdict(
            app: app, running: SemVer(0, 5, 0), onDisk: SemVer(0, 6, 0), availability: .ready
        )
        #expect(verdict == .appOlder(agent: SemVer(0, 6, 0)))
        #expect(
            verdict.message(app: app, running: SemVer(0, 5, 0), onDisk: SemVer(0, 6, 0))
                == "This app (0.5.0) is older than the agent (0.6.0)"
        )
    }

    @Test func aV2ContractHidesAllButStartStopRestart() {
        let verdict = VersionCheck.verdict(
            app: app, running: nil, onDisk: SemVer(0, 5, 0), availability: .newerContract
        )
        #expect(verdict == .newerContract)
        #expect(
            verdict.message(app: app, running: nil, onDisk: nil)
                == "This agent is newer than the app - update the app"
        )

        let kept: [WmCommand] = [.ctl(.start), .ctl(.stop), .ctl(.restart)]
        let hidden: [WmCommand] = [
            .ctl(.update(tag: "v0.6.0")), .install(watchdog: true), .toolsRun(tool: "tmux", action: "update"),
            .configSet(key: "roots", json: "[]"), .prepareCswap, .pair(code: "ABCD1234", server: "https://x"),
            .doctor, .tools,
        ]
        #expect(kept.allSatisfy { VersionCheck.allows($0, availability: .newerContract) })
        #expect(hidden.allSatisfy { !VersionCheck.allows($0, availability: .newerContract) })
        #expect(hidden.allSatisfy { VersionCheck.allows($0, availability: .ready) })
    }

    @Test func anAgentWithoutTheJsonCommandsTakesOnlyStatus() {
        let refused: [WmCommand] = [
            .doctor, .tools, .configGet, .configSet(key: "roots", json: "[]"), .prepareCswap,
            .ctl(.start), .ctl(.update(tag: "v0.5.0")), .install(watchdog: true),
            .toolsRun(tool: "tmux", action: "update"), .pair(code: "ABCD2345", server: "https://x"),
        ]

        #expect(VersionCheck.allows(.status, availability: .preContract))
        for command in refused {
            #expect(VersionCheck.refusal(command, availability: .preContract)
                == "This agent is older than the app and has no JSON commands - update it from the panel's Watchdog section")
        }
    }

    @Test func theAboutLineNamesAllThree() {
        #expect(
            VersionCheck.aboutLine(app: app, running: "0.5.0", onDisk: "0.5.0", availability: .ready, cli: "tether")
                == "App 0.5.0, agent 0.5.0 (running), tether 0.5.0 (on disk)"
        )
        #expect(
            VersionCheck.aboutLine(app: app, running: nil, onDisk: nil, availability: .missing, cli: "tether")
                == "App 0.5.0, agent not running, tether not found"
        )
        #expect(
            VersionCheck.aboutLine(app: app, running: nil, onDisk: nil, availability: .preContract, cli: "wm")
                == "App 0.5.0, agent version unknown, wm older than 0.5.0"
        )
    }

    @Test func theAboutLineNamesTheCliFound() {
        let app = SemVer(0, 6, 0)
        #expect(
            VersionCheck.aboutLine(app: app, running: "0.6.0", onDisk: "0.6.0", availability: .ready, cli: "tether")
                == "App 0.6.0, agent 0.6.0 (running), tether 0.6.0 (on disk)"
        )
        #expect(
            VersionCheck.aboutLine(app: app, running: "0.6.0", onDisk: "0.6.0", availability: .ready, cli: "wm")
                == "App 0.6.0, agent 0.6.0 (running), wm 0.6.0 (on disk)"
        )
        #expect(
            VersionCheck.aboutLine(app: app, running: nil, onDisk: nil, availability: .missing, cli: "tether")
                == "App 0.6.0, agent not running, tether not found"
        )
    }

    @Test func theAppInstallLinesNameTheReleaseAndUseAFreshFolder() {
        let download = #"d=$(mktemp -d) && gh release download v0.6.0 -R v-murygin/tether"#
            + #" -p 'Tether-*.dmg*' -D "$d" \"#
        let check = #"  && cd "$d" && shasum -a 256 -c Tether-0.6.0.dmg.sha256 && open Tether-0.6.0.dmg"#
        #expect(VersionCheck.appInstallLines(version: SemVer(0, 6, 0)) == download + "\n" + check)

        let latest = VersionCheck.appInstallLines(version: nil)
        #expect(latest.hasPrefix("d=$(mktemp -d) && gh release download -R v-murygin/tether -p 'Tether-*.dmg*'"))
        #expect(latest.contains("shasum -a 256 -c Tether-*.dmg.sha256 && open Tether-*.dmg"))
        #expect(!latest.contains("~/Downloads"))
    }

    @Test func theAgentFileAndTheWmAnswerAreReadForTheirVersions() throws {
        let decoder = ContractDecoder.make()
        let agent = try decoder.decode(AgentStatus.self, from: ContractFiles.data("status-v1.json"))
        let wm = try decoder.decode(WmStatus.self, from: ContractFiles.data("wm-status-v1.json"))

        let older = VersionCheck.verdict(app: SemVer(0, 6, 0), agent: agent, wm: wm, availability: .ready)
        let newer = VersionCheck.verdict(app: SemVer(0, 4, 1), agent: agent, wm: wm, availability: .ready)

        #expect(older == .agentOlder(target: SemVer(0, 6, 0), preContract: false))
        #expect(newer == .appOlder(agent: SemVer(0, 5, 0)))
        #expect(VersionCheck.verdict(app: app, agent: nil, wm: nil, availability: .preContract)
            == .agentOlder(target: app, preContract: true))
    }
}
