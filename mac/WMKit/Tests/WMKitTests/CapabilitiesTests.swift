import Foundation
import Testing
import WMKit

struct CapabilitiesTests {
    private func status(_ name: String, _ change: (inout [String: Any]) -> Void = { _ in }) throws -> WmStatus {
        try ContractFiles.decode(WmStatus.self, name, change)
    }

    @Test func anOldAgentStatusHasEveryNewFeatureOff() throws {
        let off = Capabilities(launcher: false, toolUpdates: false, accountSwitch: false, rename: false, join: false)
        #expect(Capabilities.from(try status("wm-status-0.5-v1.json")) == off)
        #expect(Capabilities.from(nil) == off)
    }

    @Test func aNewAgentStatusHasAllOn() throws {
        let on = Capabilities(launcher: true, toolUpdates: true, accountSwitch: true, rename: true, join: true)
        #expect(Capabilities.from(try status("wm-status-v1.json")) == on)
    }

    @Test func aMissingEntryTurnsOffOnlyItsFeature() throws {
        let entries: [(String, KeyPath<Capabilities, Bool>)] = [
            ("install --launcher", \.launcher), ("tools latest", \.toolUpdates),
            ("accounts switch", \.accountSwitch), ("machine rename", \.rename), ("join", \.join),
        ]
        let all = Capabilities.from(try status("wm-status-v1.json"))
        for (entry, feature) in entries {
            let without = Capabilities.from(try status("wm-status-v1.json") { object in
                object["commands"] = (object["commands"] as! [String]).filter { $0 != entry }
            })
            #expect(!without[keyPath: feature], "\(entry)")
            for (other, otherFeature) in entries where other != entry {
                #expect(without[keyPath: otherFeature] == all[keyPath: otherFeature], "\(entry) turned off \(other)")
            }
        }
    }

    @Test func onlyExactEntriesCount() throws {
        let capabilities = Capabilities.from(try status("wm-status-v1.json") { object in
            object["commands"] = ["join later", "install", "tools", "machine rename --dry-run"]
        })
        #expect(capabilities == Capabilities(launcher: false, toolUpdates: false, accountSwitch: false, rename: false, join: false))
    }
}
