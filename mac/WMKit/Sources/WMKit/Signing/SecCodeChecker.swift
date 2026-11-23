import Foundation
import Security

/// Checks a signature in process with the Security framework, strictly, every architecture and all
/// nested code.
public struct SecCodeChecker: CodeChecking {
    public init() {}

    public func check(_ url: URL, requirement: String) -> CodeCheckResult {
        var code: SecStaticCode?
        var status = SecStaticCodeCreateWithPath(url as CFURL, [], &code)
        guard status == errSecSuccess, let code else { return .fail(Self.message(status)) }
        var parsed: SecRequirement?
        status = SecRequirementCreateWithString(requirement as CFString, [], &parsed)
        guard status == errSecSuccess, let parsed else { return .fail(Self.message(status)) }
        let flags = SecCSFlags(rawValue: kSecCSStrictValidate | kSecCSCheckAllArchitectures | kSecCSCheckNestedCode)
        status = SecStaticCodeCheckValidityWithErrors(code, flags, parsed, nil)
        return status == errSecSuccess ? .pass : .fail(Self.message(status))
    }

    private static func message(_ status: OSStatus) -> String {
        SecCopyErrorMessageString(status, nil) as String? ?? "code signature check failed (\(status))"
    }
}
