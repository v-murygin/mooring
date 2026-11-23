import Foundation
import Testing
@testable import WMKit

/// Answers like an admin prompt: records every script it is given and returns what it was told.
final class RecordingAdminRunner: AdminScriptRunning, @unchecked Sendable {
    private let lock = NSLock()
    private var scripts: [String] = []
    var result: AdminScriptResult

    init(_ result: AdminScriptResult = .done("")) { self.result = result }

    var ran: [String] { lock.withLock { scripts } }

    func run(_ source: String) async -> AdminScriptResult {
        lock.withLock { scripts.append(source) }
        return result
    }
}

@MainActor
@Suite(.timeLimit(.minutes(1)))
struct LidSleepTests {
    /// A lid service over a mutable sleep setting; the re-read answers `afterRun` once a script ran.
    private final class World {
        var disabled: Bool?
        var afterRun: Bool??
        init(_ disabled: Bool?) { self.disabled = disabled }
    }

    private func make(
        _ world: World, _ runner: RecordingAdminRunner
    ) -> LidSleep {
        LidSleep(
            sleepDisabled: { world.disabled }, runner: runner,
            reread: {
                if let after = world.afterRun { world.disabled = after }
                return world.disabled
            }
        )
    }

    @Test func theTwoLiteralsAreExactly() {
        func script(_ value: Int, _ prompt: String) -> String {
            "do shell " + "script \"/usr/bin/pmset disablesleep \(value)\" with prompt \"\(prompt)\" "
                + "with administrator " + "privileges"
        }
        #expect(LidScripts.disableSleep
            == script(1, "Tether wants to keep this Mac awake with the lid closed."))
        #expect(LidScripts.enableSleep
            == script(0, "Tether wants to let this Mac sleep with the lid closed again."))
    }

    @Test func aCancelShowsNothing() async {
        let world = World(false)
        let lid = make(world, RecordingAdminRunner(.cancelled))
        lid.askToEnable()
        await lid.confirmEnable()
        #expect(lid.message == nil)
        #expect(!lid.working)
    }

    @Test func anotherErrorShowsItsMessage() async {
        let lid = make(World(false), RecordingAdminRunner(.failed("Operation not permitted")))
        lid.askToEnable()
        await lid.confirmEnable()
        #expect(lid.message == "Could not change the setting: Operation not permitted")
    }

    @Test func aMismatchAfterTheRereadShowsWhatPmsetSaid() async {
        let world = World(false)
        world.afterRun = .some(false)
        let lid = make(world, RecordingAdminRunner(.done("pmset: not allowed")))
        lid.askToEnable()
        await lid.confirmEnable()
        #expect(lid.message == "The setting did not change: pmset: not allowed")
    }

    @Test func aMatchAfterTheRereadShowsNothingAndFollowsTheSetting() async {
        let world = World(false)
        world.afterRun = .some(true)
        let runner = RecordingAdminRunner()
        let lid = make(world, runner)
        lid.askToEnable()
        await lid.confirmEnable()
        #expect(lid.message == nil)
        #expect(lid.state == .awake)
        #expect(runner.ran == [LidScripts.disableSleep])
    }

    @Test func nothingRunsWithoutTheConfirm() async {
        let runner = RecordingAdminRunner()
        let lid = make(World(false), runner)
        await lid.confirmEnable()
        #expect(runner.ran.isEmpty)
        lid.askToEnable()
        #expect(lid.confirming)
        #expect(runner.ran.isEmpty)
        lid.cancelConfirm()
        await lid.confirmEnable()
        #expect(runner.ran.isEmpty)
    }

    @Test func undoRunsWithoutTheConfirm() async {
        let world = World(true)
        world.afterRun = .some(false)
        let runner = RecordingAdminRunner()
        let lid = make(world, runner)
        await lid.undo()
        #expect(runner.ran == [LidScripts.enableSleep])
        #expect(lid.message == nil)
        #expect(lid.state == .sleeps)
    }

    @Test func theStateRowFollowsSleepDisabled() {
        #expect(LidText.row(.sleeps) == "Lid: the Mac sleeps when you close it")
        #expect(LidText.row(.awake)
            == "Lid: the Mac stays awake when you close it, on battery too (pmset disablesleep 1)")
        #expect(LidText.row(.unknown) == "Lid: not known")
        #expect(LidText.enableButton == "Stay Awake with Lid Closed…")
        #expect(LidText.undoButton == "Undo…")
        #expect(LidText.unknownHelp == "tether did not read this Mac's sleep setting")

        for (value, state) in [(false, LidState.sleeps), (true, .awake), (nil, .unknown)] as [(Bool?, LidState)] {
            #expect(make(World(value), RecordingAdminRunner()).state == state)
        }
        #expect(!LidState.unknown.canEnable && !LidState.unknown.canUndo)
        #expect(LidState.sleeps.canEnable && !LidState.sleeps.canUndo)
        #expect(!LidState.awake.canEnable && LidState.awake.canUndo)
    }

    @Test func theMeasuredLineIsExactly() {
        #expect(LidText.measured == """
            Measured on this MacBook: with the lid closed it slept within seconds, on battery and on power, \
            even with keep awake on; with "Stay Awake with Lid Closed" on it kept running with no pause, \
            on power and on battery.
            """)
    }

    @Test func theMenuShowsTheLineAndUndoOnlyOnALaptopWithSleepDisabled() throws {
        func facts(laptop: String, disabled: String) throws -> PowerFacts {
            let json = """
                {"source": "ac", "battery_percent": 81, "is_laptop": \(laptop),
                 "system_sleep_minutes": {"ac": 0, "battery": 0},
                 "display_sleep_minutes": {"ac": 5, "battery": 2},
                 "holders": [], "sleep_disabled": \(disabled)}
                """
            return try ContractDecoder.make().decode(PowerFacts.self, from: Data(json.utf8))
        }
        #expect(LidText.menuLine == "Stays awake with the lid closed")
        #expect(LidText.menuShows(try facts(laptop: "true", disabled: "true")))
        #expect(!LidText.menuShows(try facts(laptop: "true", disabled: "false")))
        #expect(!LidText.menuShows(try facts(laptop: "true", disabled: "null")))
        #expect(!LidText.menuShows(try facts(laptop: "false", disabled: "true")))
        #expect(!LidText.menuShows(try facts(laptop: "null", disabled: "true")))
        #expect(!LidText.menuShows(nil))
    }

    @Test func theConfirmExplainsTheAdministratorPromptAndCancelIsTheDefault() {
        let confirm = LidText.confirm
        #expect(confirm.title == "Keep This Mac Awake with the Lid Closed?")
        #expect(confirm.text == """
            Your Mac will not sleep when you close the lid, also on battery, until you undo it here. \
            A closed MacBook in a bag or on a soft surface can overheat, and on battery it runs until \
            the battery is empty. Next, macOS asks you to allow administrator access for Tether - it \
            changes only this one sleep setting.
            """)
        #expect(confirm.actionTitle == "Continue")
        #expect(confirm.cancelTitle == "Cancel")
    }

    @Test func theBuiltAlertMakesCancelTheDefaultAndOnlyCancelAnswersEscape() {
        let built = LidConfirmAlert.make(LidText.confirm)
        let buttons = built.alert.buttons
        #expect(buttons.map(\.title) == ["Cancel", "Continue"])
        #expect(buttons[0].keyEquivalent == "\r")
        #expect(buttons[1].keyEquivalent.isEmpty)
        #expect(built.alert.messageText == LidText.confirm.title)
        #expect(built.alert.informativeText == LidText.confirm.text)
        #expect(built.isEscape(keyCode: 53))
        #expect(!built.isEscape(keyCode: 36))
        #expect(built.cancel === buttons[0])
    }

    @Test func aStaleErrorClearsWhenTheLiveStateChanges() async {
        let world = World(false)
        let lid = make(world, RecordingAdminRunner(.failed("No")))
        lid.askToEnable()
        await lid.confirmEnable()
        #expect(lid.message != nil)
        world.disabled = true
        #expect(lid.message == nil)
    }

    @Test func aFailedRereadSaysTheSettingCouldNotBeRead() async {
        let lid = LidSleep(
            sleepDisabled: { true }, runner: RecordingAdminRunner(), reread: { nil }
        )
        await lid.undo()
        #expect(lid.message == "Could not read the setting afterwards.")
    }

    @Test func theClosedDisplayLinkIsTheAppleArticle() {
        #expect(LidText.closedDisplayURL.absoluteString == "https://support.apple.com/en-us/102501")
        #expect(LidText.closedDisplayLink == "About closed-display mode")
    }

    @Test func aFreshLaunchShowsTheLiveSettingNeverARememberedOne() async {
        let world = World(true)
        let first = make(world, RecordingAdminRunner())
        #expect(first.state == .awake)
        world.disabled = false
        let second = make(world, RecordingAdminRunner())
        #expect(second.state == .sleeps)
        #expect(first.state == .sleeps)
    }

    @Test func theFixtureRunnerAnswersFromItsFile() async throws {
        let folder = TempFolder()
        let file = folder.file("lid.txt")
        let runner = ScenarioLidRunner(answerFile: file)
        #expect(await runner.run(LidScripts.disableSleep) == .done(""))
        try "cancel\n".write(to: file, atomically: true, encoding: .utf8)
        #expect(await runner.run(LidScripts.disableSleep) == .cancelled)
        try "error No way\n".write(to: file, atomically: true, encoding: .utf8)
        #expect(await runner.run(LidScripts.disableSleep) == .failed("No way"))
        try "ok\n".write(to: file, atomically: true, encoding: .utf8)
        #expect(await runner.run(LidScripts.disableSleep) == .done(""))
    }
}
