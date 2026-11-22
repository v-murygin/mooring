import Foundation

/// One line of `wm join --server <url> --name <name> --json`.
public enum JoinEvent: Decodable, Sendable, Equatable {
    /// The request reached core; the panel shows the same fingerprint.
    case request(id: String, fingerprint: String, expiresAt: Date, server: String)
    /// Printed only when reaching core starts or stops working.
    case waiting(reachable: Bool)
    /// The last line.
    case done(ok: Bool, machineID: Int?, name: String?, error: WmFailure?)

    private enum CodingKeys: String, CodingKey {
        case t, id, fingerprint, expiresAt, server, reachable, ok, machineId, name, error
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        switch try container.decode(String.self, forKey: .t) {
        case "request":
            self = .request(
                id: try container.decode(String.self, forKey: .id),
                fingerprint: try container.decode(String.self, forKey: .fingerprint),
                expiresAt: try container.decode(Date.self, forKey: .expiresAt),
                server: try container.decode(String.self, forKey: .server)
            )
        case "waiting":
            self = .waiting(reachable: try container.decode(Bool.self, forKey: .reachable))
        case "done":
            self = .done(
                ok: try container.decode(Bool.self, forKey: .ok),
                machineID: try container.decodeIfPresent(Int.self, forKey: .machineId),
                name: try container.decodeIfPresent(String.self, forKey: .name),
                error: try container.decodeIfPresent(WmFailure.self, forKey: .error)
            )
        case let kind:
            throw DecodingError.dataCorruptedError(
                forKey: .t, in: container, debugDescription: "unknown line kind \(kind)"
            )
        }
    }
}
