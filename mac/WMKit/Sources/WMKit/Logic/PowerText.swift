import Foundation

/// What the Power tab says about this Mac's own sleep settings and about the lid.
public enum PowerText {
    /// Idle system sleep as the value of a row: "never on power, never on battery".
    public static func idleSleep(_ facts: PowerFacts) -> String {
        sleep(facts.systemSleepMinutes, laptop: facts.isLaptop == true)
    }

    public static func displaySleep(_ facts: PowerFacts) -> String {
        sleep(facts.displaySleepMinutes, laptop: facts.isLaptop == true)
    }

    private static func sleep(_ minutes: PowerFacts.SleepMinutes?, laptop: Bool) -> String {
        guard laptop else { return phrase(minutes?.ac, source: nil, afterMinutes: false) }
        let onPower = phrase(minutes?.ac, source: "power", afterMinutes: false)
        let onBattery = phrase(minutes?.battery, source: "battery", afterMinutes: (minutes?.ac ?? 0) > 0)
        return onPower + ", " + onBattery
    }

    /// `afterMinutes` drops the repeated "after" when the part before it said minutes.
    private static func phrase(_ minutes: Int?, source: String?, afterMinutes: Bool) -> String {
        let place = source.map { " on " + $0 } ?? ""
        switch minutes {
        case nil: return "unknown" + place
        case 0?: return "never" + place
        case let value?: return (afterMinutes ? "" : "after ") + "\(value) min" + place
        }
    }

    /// Other programs that keep this Mac awake, or nil when there are none. The system's own
    /// power daemon holds one whenever the display is on, which no one can act on.
    public static func holders(_ facts: PowerFacts) -> String? {
        var names: [String] = []
        for holder in facts.holders ?? [] {
            guard let name = holder.name, !name.isEmpty, name != systemDaemon, !names.contains(name) else {
                continue
            }
            names.append(name)
        }
        return names.isEmpty ? nil : "Also keeping this Mac awake: " + names.joined(separator: ", ")
    }

    private static let systemDaemon = "powerd"

    /// Only a laptop has a lid; a Mac whose kind is not known shows no lid box.
    public static func showsLidBox(_ facts: PowerFacts?) -> Bool {
        facts?.isLaptop == true
    }

    /// Hidden only on a Mac known to be a desktop; an unknown kind keeps the choice.
    public static func showsPowerChoice(_ facts: PowerFacts?) -> Bool {
        facts?.isLaptop != false
    }

    /// Said under the power choice while the kind of Mac is not known.
    public static func powerChoiceNote(_ facts: PowerFacts?) -> String? {
        facts?.isLaptop == nil ? "Only matters on a laptop." : nil
    }

    /// The System Settings pane that holds these settings.
    public static func settingsPane(_ facts: PowerFacts) -> String {
        facts.isLaptop == true ? "Battery" : "Energy"
    }

    /// What the lid box says first: why a closed MacBook stops, and the one way it keeps running.
    public static let lidExplanation = """
        With the lid closed a MacBook sleeps, and everything stops: the agent, your sessions and \
        their connection. Keep awake cannot prevent it - macOS forces this sleep. A MacBook keeps \
        running with the lid closed in closed-display mode: on power, with an external display \
        connected.
        """
}
