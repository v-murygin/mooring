import Foundation

/// uv's receipt of the installed agent, `<uv tool dir>/workflow-murygin/uv-receipt.toml`.
public enum ReceiptParser {
    /// `git+<url before ?>@{tag}#subdirectory=<subdirectory>`, the rule the agent's own update
    /// uses, from the `git = "..."` value of the receipt's workflow-murygin requirement; `{tag}`
    /// is where the release tag goes.
    /// nil when the receipt has no git value.
    public static func installSource(receipt: String) -> String? {
        let requirement = receipt.matches(of: /\{[^{}]*\}/).lazy
            .map { String($0.output) }
            .first { $0.contains(/\bname\s*=\s*"workflow-murygin"/) }
        guard let requirement, let match = requirement.firstMatch(of: /\bgit\s*=\s*"([^"]+)"/) else {
            return nil
        }
        let git = String(match.output.1)
        let url = git.prefix { $0 != "?" }
        let query = git.dropFirst(url.count + 1).prefix { $0 != "#" }
        let subdirectory = value(of: "subdirectory", in: query) ?? ""
        let source = "git+\(url)@{tag}"
        return subdirectory.isEmpty ? source : "\(source)#subdirectory=\(subdirectory)"
    }

    /// A query value decoded the way a URL query is: `+` is a space, `%xx` a byte.
    private static func value(of key: String, in query: Substring) -> String? {
        for pair in query.split(separator: "&") {
            let parts = pair.split(separator: "=", maxSplits: 1)
            if parts.count == 2, parts[0] == key {
                return String(parts[1]).replacingOccurrences(of: "+", with: " ").removingPercentEncoding
            }
        }
        return nil
    }
}
