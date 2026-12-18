import Foundation

/// What a pairing link fills into the Pair sheet.
public struct PairDraft: Equatable, Sendable {
    public let server: URL
    public let code: String

    public init(server: URL, code: String) {
        self.server = server
        self.code = code
    }
}

/// Why a link fills nothing.
public enum PairLinkRefusal: Error, Equatable, Sendable {
    case notAPairingLink
    case anotherServer(host: String)
    case badCode

    public var reason: String {
        switch self {
        case .notAPairingLink: "it is not a pairing link"
        case .anotherServer(let host): "it names another server (\(host))"
        case .badCode: "the code is not a pairing code"
        }
    }

    public var message: String {
        "This link cannot pair this Mac: \(reason). Pair by hand in Settings > Connection."
    }
}

/// `mooring://pair?server=<url>&code=<code>`, or the same with `wm-murygin://`, which the panel's
/// Add machine dialog opens.
/// A web page can open such a link too, so it pairs only with the built-in server.
public enum PairLink {
    public static let schemes = ["mooring", "wm-murygin"]
    /// The panel's pairing codes: 8 characters without 0, O, 1 or I.
    public static let alphabet = Set("ABCDEFGHJKLMNPQRSTUVWXYZ23456789")
    public static let codeLength = 8

    public static func parse(_ url: URL) -> Result<PairDraft, PairLinkRefusal> {
        guard
            let parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
            let scheme = parts.scheme?.lowercased(), schemes.contains(scheme),
            parts.host?.lowercased() == "pair",
            parts.path.isEmpty || parts.path == "/",
            let items = parts.queryItems,
            let server = only("server", in: items), !server.isEmpty
        else { return .failure(.notAPairingLink) }
        guard isBuiltIn(server) else {
            return .failure(.anotherServer(host: shown(server)))
        }
        guard let code = only("code", in: items).flatMap(code) else {
            return .failure(.badCode)
        }
        return .success(PairDraft(server: AppIdentity.builtInServer, code: code))
    }

    /// The code as wm gets it, upper-case; nil when it is not a pairing code.
    public static func code(_ text: String) -> String? {
        let code = text.trimmingCharacters(in: .whitespaces).uppercased()
        guard code.count == codeLength, code.allSatisfy(alphabet.contains) else { return nil }
        return code
    }

    /// The value of the one item named `name`; nil when there is none or more than one.
    private static func only(_ name: String, in items: [URLQueryItem]) -> String? {
        let matches = items.filter { $0.name == name }
        return matches.count == 1 ? matches[0].value : nil
    }

    /// https, the built-in host, and nothing else: no port, path, query, fragment or user part.
    private static func isBuiltIn(_ server: String) -> Bool {
        guard let parts = URLComponents(string: server) else { return false }
        return parts.scheme == "https"
            && parts.host?.lowercased() == AppIdentity.builtInServer.host()
            && parts.port == nil
            && parts.user == nil && parts.password == nil
            && parts.path.isEmpty
            && parts.query == nil && parts.fragment == nil
    }

    /// Another host by its name; the built-in host with something added as written, on one line:
    /// the text comes from a web page.
    private static func shown(_ server: String) -> String {
        let breaks = CharacterSet.controlCharacters.union(.newlines)
        let line = server.unicodeScalars.map { breaks.contains($0) ? " " : String($0) }.joined()
        let text = String(line.prefix(80))
        guard let host = URLComponents(string: server)?.host, !host.isEmpty,
              host.lowercased() != AppIdentity.builtInServer.host()
        else { return text }
        return String(host.prefix(80))
    }
}
