import Foundation
import Testing
import WMKit

struct DiagnosticsBundleTests {
    static let credentialsFile = "credentials" + ".json"

    static func bundle(
        status: DiagnosticsPart? = nil,
        doctor: DiagnosticsPart? = nil,
        tools: DiagnosticsPart? = nil,
        agentLog: [String] = [],
        watchdogLog: [String] = []
    ) throws -> String {
        DiagnosticsBundle.make(
            app: "0.5.0",
            macOS: "Version 27.2 (Build 27C55)",
            model: "Mac16,5",
            status: try status ?? .answer(ContractFiles.data("wm-status-v1.json")),
            doctor: try doctor ?? .answer(ContractFiles.data("wm-doctor-v1.json")),
            tools: try tools ?? .answer(ContractFiles.data("wm-tools-v1.json")),
            agentLog: agentLog,
            watchdogLog: watchdogLog
        )
    }

    @Test func appMacOSAndModelLinesComeFirst() throws {
        let lines = try Self.bundle().split(separator: "\n").prefix(3).map(String.init)
        #expect(lines == ["App: 0.5.0", "macOS: Version 27.2 (Build 27C55)", "Model: Mac16,5"])
    }

    @Test func noEmailAnywhere() throws {
        let text = try Self.bundle(
            agentLog: ["2026-11-22 05:01:12,345 INFO wm_agent.accounts switched to owner@example.org"],
            watchdogLog: ["mail me at someone.else+tag@mail.example.com"]
        )
        #expect(!text.contains("@"))
        #expect(!text.contains("a@example.com"))
        #expect(text.contains("switched to"))
    }

    @Test func accountsBecomeNumberAliasAndActive() throws {
        let scrubbed = DiagnosticsBundle.scrubAccounts(try ContractFiles.data("wm-status-v1.json"))
        let object = try JSONSerialization.jsonObject(with: scrubbed) as! [String: Any]
        let agent = object["agent"] as! [String: Any]
        let accounts = (agent["cswap"] as! [String: Any])["accounts"] as! [[String: Any]]
        #expect(accounts.count == 1)
        #expect(Set(accounts[0].keys) == ["number", "alias", "active"])
        #expect(accounts[0]["number"] as? Int == 1)
        #expect(accounts[0]["alias"] as? String == "work")
        #expect(accounts[0]["active"] as? Bool == false)
        #expect((agent["cswap"] as! [String: Any])["active"] as? Int == 2)
        let perAgent = agent["accounts"] as! [[String: Any]]
        #expect(perAgent.map { Set($0.keys) } == Array(repeating: ["agent", "id", "active", "signed_in"], count: 2))
        #expect(perAgent.map { $0["agent"] as? String } == ["claude", "codex"])
    }

    @Test func aStatusFileAloneIsScrubbedToo() throws {
        let scrubbed = DiagnosticsBundle.scrubAccounts(try ContractFiles.data("status-v1.json"))
        let text = String(decoding: scrubbed, as: UTF8.self)
        #expect(!text.contains("email"))
        #expect(!text.contains("usage"))
    }

    @Test func noCredentialsPathOrTokenKey() throws {
        var object = try ContractFiles.object("wm-status-v1.json")
        object["token"] = "tok-secret-1"
        object["credentials"] = "/Users/owner/.config/workflow-murygin/" + Self.credentialsFile
        var jobs = object["jobs"] as! [String: Any]
        jobs["auth"] = ["access_token": "tok-secret-2", "Token": "tok-secret-3"]
        object["jobs"] = jobs
        let text = try Self.bundle(
            status: .answer(ContractFiles.json(object)),
            agentLog: ["could not read /Users/owner/.config/workflow-murygin/" + Self.credentialsFile]
        )
        #expect(!text.contains("tok-secret"))
        #expect(text.range(of: #"(?i)token"\s*:"#, options: .regularExpression) == nil)
        #expect(!text.contains(Self.credentialsFile))
    }

    @Test func aTokenValueInALogLineIsRemoved() throws {
        let text = try Self.bundle(agentLog: [
            "sent a bearer wmt_abc123secret to core",
            "config token=wmt_def456secret loaded",
            #"payload {"token": "wmt_ghi789secret"}"#,
        ])
        #expect(!text.contains("secret"))
        #expect(text.contains("sent a bearer (removed) to core"))
    }

    @Test func eachPartHasItsHeadingAndAMissingAnswerSaysWhy() throws {
        let text = try Self.bundle(
            doctor: .problem("mooring did not answer in 30 s"),
            agentLog: ["agent line"],
            watchdogLog: ["watchdog line"]
        )
        let headings = text.split(separator: "\n").filter { $0.hasPrefix("== ") }.map(String.init)
        #expect(headings == [
            "== mooring status --json", "== mooring doctor --json", "== mooring tools --json",
            "== agent.log (last 200 lines)", "== workflow-murygin-watchdog.err.log (last 200 lines)",
        ])
        #expect(text.contains("mooring did not answer in 30 s"))
        #expect(text.contains("agent line"))
        #expect(text.contains("watchdog line"))
    }

    @Test func onlyTheLast200LogLinesAreKept() throws {
        let lines = (1...300).map { "line \($0)" }
        let text = try Self.bundle(agentLog: lines)
        #expect(!text.contains("line 100\n"))
        #expect(text.contains("line 101\n"))
        #expect(text.contains("line 300\n"))
    }
}
