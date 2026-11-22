/// One value of a closed list in the contract: a value this app knows, or a newer agent's
/// value kept as its text. A value the app does not know never makes the document unreadable.
public enum ContractEnum<Known: RawRepresentable & Hashable & Sendable>: Decodable, Hashable, Sendable
where Known.RawValue == String {
    case known(Known)
    case unknown(String)

    public init(_ value: Known) {
        self = .known(value)
    }

    public init(from decoder: Decoder) throws {
        let text = try decoder.singleValueContainer().decode(String.self)
        self = Known(rawValue: text).map(ContractEnum.known) ?? .unknown(text)
    }

    /// nil for a value this app does not know.
    public var value: Known? {
        if case .known(let value) = self { value } else { nil }
    }

    /// The value as the agent wrote it.
    public var text: String {
        switch self {
        case .known(let value): value.rawValue
        case .unknown(let text): text
        }
    }
}
