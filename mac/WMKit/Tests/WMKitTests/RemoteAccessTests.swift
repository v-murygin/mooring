import Foundation
import Testing
import WMKit

/// The admin prompt as a recording: it answers `result` and runs nothing.
final class RecordingAdminRunner: AdminScriptRunning, @unchecked Sendable {
    var result: AdminScriptResult = .done("")
    private(set) var ran: [String] = []
    var onRun: (() -> Void)?

    func run(_ source: String) async -> AdminScriptResult {
        ran.append(source)
        onRun?()
        return result
    }
}

@MainActor
struct RemoteAccessTests {
    final class Rule {
        var there = false
    }

    static func make(_ rule: Rule, _ runner: RecordingAdminRunner, user: String = "owner") -> RemoteAccess {
        RemoteAccess(user: user, runner: runner, isGranted: { rule.there })
    }

    @Test func theRuleAllowsExactlyTheTwoPmsetCommands() throws {
        #expect(RemoteAccessScripts.rule(user: "owner")
            == "owner ALL=(root) NOPASSWD: /usr/bin/pmset -a disablesleep 0, /usr/bin/pmset -a disablesleep 1")
        let script = try #require(RemoteAccessScripts.install(user: "owner"))
        #expect(script.contains("/usr/sbin/visudo -cf"))
        #expect(script.contains("install -m 0440 -o root -g wheel"))
        #expect(script.contains(RemoteAccessScripts.sudoersPath))
        #expect(script.hasSuffix("privileges"))
    }

    @Test func aNameThatCouldBreakOutOfTheRuleIsRefused() {
        for name in ["", "o'wner", "a b", "x;rm", "$(id)", "-root", String(repeating: "a", count: 40)] {
            #expect(RemoteAccessScripts.install(user: name) == nil)
        }
        #expect(RemoteAccessScripts.install(user: "first.last_2-x") != nil)
    }

    @Test func allowRunsOnlyAfterTheConfirm() async {
        let rule = Rule()
        let runner = RecordingAdminRunner()
        runner.onRun = { rule.there = true }
        let access = Self.make(rule, runner)
        await access.confirmAllow()
        #expect(runner.ran.isEmpty)
        access.askToAllow()
        #expect(access.confirming)
        await access.confirmAllow()
        #expect(runner.ran.count == 1 && access.granted && access.message == nil)
    }

    @Test func aCancelChangesNothingAndSaysNothing() async {
        let rule = Rule()
        let runner = RecordingAdminRunner()
        runner.result = .cancelled
        let access = Self.make(rule, runner)
        access.askToAllow()
        await access.confirmAllow()
        #expect(!access.granted && access.message == nil)
    }

    @Test func aScriptThatRanButLeftNoRuleSaysSo() async {
        let access = Self.make(Rule(), RecordingAdminRunner())
        access.askToAllow()
        await access.confirmAllow()
        #expect(access.message == RemoteAccessText.notChanged)
    }

    @Test func aFailureIsShown() async {
        let runner = RecordingAdminRunner()
        runner.result = .failed("visudo: syntax error")
        let access = Self.make(Rule(), runner)
        access.askToAllow()
        await access.confirmAllow()
        #expect(access.message == "Could not change the permission: visudo: syntax error")
    }

    @Test func removeGoesStraightToThePromptAndLetsTheMacSleep() async {
        let rule = Rule()
        rule.there = true
        let runner = RecordingAdminRunner()
        runner.onRun = { rule.there = false }
        let access = Self.make(rule, runner)
        await access.remove()
        #expect(runner.ran == [RemoteAccessScripts.remove])
        #expect(RemoteAccessScripts.remove.contains("/usr/bin/pmset -a disablesleep 0"))
        #expect(!access.granted)
    }

    @Test func theLineSaysWhatRemoteAccessDoesNow() throws {
        func state(_ json: String) throws -> RemoteAccessState {
            try ContractDecoder.make().decode(RemoteAccessState.self, from: Data(json.utf8))
        }
        let on = try state(#"{"mode": "always", "battery_floor": 20, "state": "on"}"#)
        #expect(RemoteAccessText.line(on) == "Available remotely - the lid can be closed")
        #expect(RemoteAccessText.menuShows(on))
        let low = try state(#"{"mode": "always", "battery_floor": 30, "state": "paused_battery"}"#)
        #expect(RemoteAccessText.line(low) == "Paused - battery under 30%")
        #expect(RemoteAccessText.menuLine(on) == "On · lid can be closed")
        #expect(RemoteAccessText.menuLine(low) == "Paused · battery under 30%")
        let off = try state(#"{"mode": "off", "battery_floor": 20, "state": "off"}"#)
        #expect(!RemoteAccessText.menuShows(off))
        let newer = try state(#"{"mode": "always", "battery_floor": 20, "state": "napping"}"#)
        #expect(RemoteAccessText.line(newer) == "napping")
        #expect(RemoteAccessText.line(nil) == "Not reported yet")
        #expect(RemoteAccessText.menuLine(newer) == "napping")
        #expect(RemoteAccessText.menuLine(nil) == "Not reported yet")
    }
}
