import Foundation

/// What a typed machine name is worth sending.
public enum NameCheck: Equatable, Sendable {
    /// The name as core will store it: trimmed.
    case ok(String)
    case empty
    /// The same as the current name.
    case unchanged
    case tooLong
}

/// Core's rule for a machine name, so the app never sends one core refuses: trimmed with Python's
/// `str.strip()` whitespace, then 1 to 100 characters as Python counts them, Unicode scalars.
public enum NameRule {
    public static let maxScalars = 100

    /// The code points Python's `str.isspace()` is true for; Swift's whitespace set lacks
    /// U+001C to U+001F.
    static let whitespace: Set<Unicode.Scalar> = Set(
        ([0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x1C, 0x1D, 0x1E, 0x1F, 0x20, 0x85, 0xA0, 0x1680]
            + Array(0x2000...0x200A) + [0x2028, 0x2029, 0x202F, 0x205F, 0x3000])
            .compactMap(Unicode.Scalar.init)
    )

    public static func trimmed(_ text: String) -> String {
        var scalars = Substring(text).unicodeScalars[...]
        while let first = scalars.first, whitespace.contains(first) { scalars.removeFirst() }
        while let last = scalars.last, whitespace.contains(last) { scalars.removeLast() }
        return String(String.UnicodeScalarView(scalars))
    }

    public static func check(_ text: String, current: String?) -> NameCheck {
        let name = trimmed(text)
        if name.isEmpty { return .empty }
        if name == current { return .unchanged }
        if name.unicodeScalars.count > maxScalars { return .tooLong }
        return .ok(name)
    }

    /// The line under the field; empty and unchanged only dim the button.
    public static func message(_ check: NameCheck) -> String? {
        check == .tooLong ? "Use at most \(maxScalars) characters." : nil
    }
}

/// How Settings > Connection renames this Mac.
public enum RenameOffer: Equatable, Sendable {
    /// Rename… opens the sheet.
    case rename
    /// An agent before `mooring machine rename`: the panel's page of this machine.
    case inPanel(URL)
    /// Not paired, or nothing to open.
    case none

    public static let inPanelTitle = "Rename in the Panel"

    public static func evaluate(_ wm: WmStatus?, display: ConnectionDisplay) -> RenameOffer {
        guard let wm, wm.paired else { return .none }
        if Capabilities.from(wm).rename { return .rename }
        return display.machineURL.map(RenameOffer.inPanel) ?? .none
    }
}
