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

    @Test func powerdIsLeftOutOnlyForItsDisplayOnAssertion() throws {
        let display = #"{"pid": 359, "name": "powerd", "assertion": "PreventUserIdleSystemSleep", "named": "Powerd - Prevent sleep while display is on"}"#
        let other = #"{"pid": 359, "name": "powerd", "assertion": "PreventSystemSleep", "named": "Powerd - Sharing in progress"}"#
        #expect(PowerText.holders(try facts(holders: "[\(display)]")) == nil)
        #expect(PowerText.holders(try facts(holders: "[\(display), \(other)]")) == "Also keeping this Mac awake: powerd")
        // An agent before 0.12 sends no assertion name: powerd stays left out by its name.
        #expect(PowerText.holders(try facts(holders: "[\(holder(359, "powerd"))]")) == nil)
    }
}
