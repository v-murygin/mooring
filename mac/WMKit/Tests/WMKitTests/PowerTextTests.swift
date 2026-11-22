import Foundation
import Testing
import WMKit

struct PowerTextTests {
    private func facts(
        laptop: Bool? = true,
        idle: String = #"{"ac": 0, "battery": 0}"#,
        display: String = #"{"ac": 5, "battery": 2}"#,
        holders: String = "[]",
        sleepDisabled: String = "false"
    ) throws -> PowerFacts {
        let json = """
            {"source": "ac", "battery_percent": 81, "is_laptop": \(laptop.map(String.init) ?? "null"),
             "system_sleep_minutes": \(idle), "display_sleep_minutes": \(display),
             "holders": \(holders), "sleep_disabled": \(sleepDisabled)}
            """
        return try ContractDecoder.make().decode(PowerFacts.self, from: Data(json.utf8))
    }

    private func holder(_ pid: Int, _ name: String) -> String {
        #"{"pid": \#(pid), "name": "\#(name)", "assertion": "PreventUserIdleSystemSleep"}"#
    }

    @Test func neverOnPowerNeverOnBattery() throws {
        #expect(PowerText.idleSleep(try facts()) == "never on power, never on battery")
    }

    @Test func minutesOnPowerAndOnBattery() throws {
        let power = try facts()
        #expect(PowerText.displaySleep(power) == "after 5 min on power, 2 min on battery")
        let mixed = try facts(idle: #"{"ac": 0, "battery": 10}"#)
        #expect(PowerText.idleSleep(mixed) == "never on power, after 10 min on battery")
    }

    @Test func aReadingThatIsMissingSaysUnknown() throws {
        let partial = try facts(idle: #"{"ac": 0, "battery": null}"#)
        #expect(PowerText.idleSleep(partial) == "never on power, unknown on battery")
    }

    @Test func aDesktopHasNoLidBoxAndNoPowerChoice() throws {
        let desktop = try facts(
            laptop: false, idle: #"{"ac": 0, "battery": null}"#, display: #"{"ac": 10, "battery": null}"#
        )
        #expect(!PowerText.showsLidBox(desktop))
        #expect(!PowerText.showsPowerChoice(desktop))
        #expect(PowerText.powerChoiceNote(desktop) == nil)
        #expect(PowerText.idleSleep(desktop) == "never")
        #expect(PowerText.displaySleep(desktop) == "after 10 min")
        #expect(PowerText.settingsPane(desktop) == "Energy")

        let laptop = try facts()
        #expect(PowerText.showsLidBox(laptop) && PowerText.showsPowerChoice(laptop))
        #expect(PowerText.settingsPane(laptop) == "Battery")
    }

    @Test func anUnknownKindOfMacKeepsThePowerChoiceWithANoteAndHidesTheLidBox() throws {
        let unknown = try facts(laptop: nil)
        for facts in [unknown, nil] {
            #expect(PowerText.showsPowerChoice(facts))
            #expect(PowerText.powerChoiceNote(facts) == "Only matters on a laptop.")
            #expect(!PowerText.showsLidBox(facts))
        }
        #expect(PowerText.powerChoiceNote(try facts()) == nil)
    }

    @Test func holdersAreNamedOnce() throws {
        let one = try facts(holders: "[\(holder(88150, "PixelDancer"))]")
        #expect(PowerText.holders(one) == "Also keeping this Mac awake: PixelDancer")

        let many = try facts(holders: """
            [\(holder(88150, "PixelDancer")), \(holder(9, "PixelDancer")), \(holder(70, "Amphetamine"))]
            """)
        #expect(PowerText.holders(many) == "Also keeping this Mac awake: PixelDancer, Amphetamine")
    }

    @Test func theSystemsOwnDisplayOnHoldIsNotListed() throws {
        let onlySystem = try facts(holders: "[\(holder(359, "powerd"))]")
        #expect(PowerText.holders(onlySystem) == nil)
        let both = try facts(holders: "[\(holder(359, "powerd")), \(holder(88150, "PixelDancer"))]")
        #expect(PowerText.holders(both) == "Also keeping this Mac awake: PixelDancer")
        #expect(PowerText.holders(try facts(holders: "[]")) == nil)
        #expect(PowerText.holders(try facts(holders: "null")) == nil)
    }

    @Test func theLidBoxHasTheExplanationTheDisableLineTheWarningAndTheUndoLineInOrder() {
        let lines = PowerText.lidBox(sleepDisabled: false)

        #expect(lines.count == 5)
        guard lines.count == 5 else { return }
        #expect(lines[0].isText(containing: "With the lid closed a MacBook sleeps, and everything stops"))
        #expect(lines[0].isText(containing: "this app never changes it"))
        #expect(lines[1].isText(containing: "If you accept the risk"))
        #expect(lines[2] == .copy("sudo pmset disablesleep 1"))
        #expect(lines[3].isText(containing: "Warning: a closed MacBook in a bag"))
        #expect(lines[4] == .copy("sudo pmset disablesleep 0"))
    }

    @Test func anUnknownSleepSettingSaysItIsNotKnownBeforeBothLines() {
        let lines = PowerText.lidBox(sleepDisabled: nil)

        #expect(lines.first == .text(
            "Whether sleep is disabled on this Mac is not known: the agent did not read it."
        ))
        #expect(Array(lines.dropFirst()) == PowerText.lidBox(sleepDisabled: false))
    }

    @Test func withSleepDisabledTheBoxLeadsWithTheDisabledNoteAndTheUndoLine() {
        let lines = PowerText.lidBox(sleepDisabled: true)

        #expect(lines.first == .text(
            "Sleep is disabled on this Mac (pmset disablesleep 1): the lid does not stop it now."
        ))
        let undo = lines.firstIndex(of: .copy("sudo pmset disablesleep 0"))
        #expect(undo == 2)
        #expect(!lines.contains(.copy("sudo pmset disablesleep 1")))
        #expect(lines[1].isText(containing: "Undo it when you no longer need it"))
        #expect(lines.last?.isText(containing: "Normally, with the lid closed a MacBook sleeps") == true)
    }

    @Test func onlyTheTwoPmsetLinesAreCopyable() {
        for disabled in [true, false, nil] {
            let copies = PowerText.lidBox(sleepDisabled: disabled).compactMap { line -> String? in
                if case .copy(let text) = line { text } else { nil }
            }
            #expect(copies.allSatisfy { $0.hasPrefix("sudo pmset disablesleep ") })
        }
    }

    @Test func noLineIsShownUntilTheLidIsMeasured() {
        #expect(PowerText.lidResult == nil)
        #expect(PowerText.measured == nil)
    }

    @Test func aMeasuredResultReadsAsTheExactLine() {
        #expect(PowerText.measuredLine("the Mac slept.") == "Measured on this MacBook: the Mac slept.")
    }
}

private extension LidLine {
    func isText(containing part: String) -> Bool {
        if case .text(let text) = self { text.contains(part) } else { false }
    }
}
