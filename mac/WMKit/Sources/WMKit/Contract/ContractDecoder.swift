import Foundation

/// The result of reading one contract document.
public enum ContractReading<Value> {
    case value(Value)
    /// Its `"v"` is above the version this app reads.
    case newer(version: Int)
    case unreadable(String)
}

extension ContractReading: Sendable where Value: Sendable {}
extension ContractReading: Equatable where Value: Equatable {}

public enum ContractDecoder {
    /// snake_case keys and UTC ISO 8601 times with seconds and `Z`.
    public static func make() -> JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        decoder.dateDecodingStrategy = .iso8601
        return decoder
    }

    /// Checks `"v"` before anything else: a newer document may have any shape at all.
    public static func read<Value: Decodable>(_ type: Value.Type, from data: Data) -> ContractReading<Value> {
        if let version = ContractVersion.of(data), version > ContractVersion.supported {
            return .newer(version: version)
        }
        do {
            return .value(try make().decode(Value.self, from: data))
        } catch {
            return .unreadable(describe(error))
        }
    }

    /// Where the decoding failed, without any value from the document.
    static func describe(_ error: Error) -> String {
        guard let error = error as? DecodingError else { return "not JSON" }
        let context: DecodingError.Context
        switch error {
        case .typeMismatch(_, let found), .valueNotFound(_, let found), .dataCorrupted(let found):
            context = found
        case .keyNotFound(let key, let found):
            return "missing \(path(found.codingPath + [key]))"
        @unknown default:
            return "not the contract"
        }
        return context.codingPath.isEmpty ? "not JSON" : "bad value at \(path(context.codingPath))"
    }

    private static func path(_ keys: [CodingKey]) -> String {
        keys.map { $0.intValue.map { "[\($0)]" } ?? ".\($0.stringValue)" }.joined()
    }
}
