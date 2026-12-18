import Foundation
import Testing
@testable import WMKit

struct CodeRequirementTests {
    private let folder = TempFolder()

    @Test func theRequirementLiteralForAnIdentifier() {
        let requirement = CodeRequirement.developerID(identifier: "com.murygin.workflow-murygin.app.agent-launcher")

        #expect(requirement == """
            anchor apple generic and identifier "com.murygin.workflow-murygin.app.agent-launcher" and \
            certificate 1[field.1.2.840.113635.100.6.2.6] exists and \
            certificate leaf[field.1.2.840.113635.100.6.1.13] exists and \
            certificate leaf[subject.OU] = "S5W3985ZD8"
            """)
    }

    @Test func theLauncherIdentifierIsTheAppsPlusAgentLauncher() {
        #expect(CodeRequirement.launcherIdentifier == "com.murygin.workflow-murygin.app.agent-launcher")
    }

    @Test func theRealCheckerRefusesAnUnsignedTempBundle() throws {
        let app = folder.url.appending(path: "Unsigned.app", directoryHint: .isDirectory)
        let macOS = app.appending(path: "Contents/MacOS", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: macOS, withIntermediateDirectories: true)
        let plist = ["CFBundleExecutable": "run", "CFBundleIdentifier": "wm-test.unsigned"]
        try PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0)
            .write(to: app.appending(path: "Contents/Info.plist"))
        let executable = macOS.appending(path: "run")
        try "#!/bin/sh\nexit 0\n".write(to: executable, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: executable.path)

        let result = SecCodeChecker().check(app, requirement: CodeRequirement.developerID(identifier: "wm-test.unsigned"))

        guard case .fail(let reason) = result else {
            Issue.record("an unsigned bundle passed")
            return
        }
        #expect(reason == "code object is not signed at all")
    }

    @Test func theRealCheckerRefusesTheLauncherBuiltHere() {
        let launcher = Bundle(for: TempFolder.self).bundleURL
            .deletingLastPathComponent().appending(path: "agent-launcher")

        let result = SecCodeChecker().check(
            launcher, requirement: CodeRequirement.developerID(identifier: CodeRequirement.launcherIdentifier)
        )

        #expect(FileManager.default.isExecutableFile(atPath: launcher.path))
        #expect(result != .pass)
    }

    @Test func theReleaseScriptChecksTheSameRequirement() throws {
        let script = try String(
            contentsOf: ContractFiles.repoFolder.appending(path: "scripts/build_mac_app.sh"), encoding: .utf8
        )
        func value(_ name: String) throws -> String {
            let line = try #require(script.split(separator: "\n").first { $0.hasPrefix("\(name)=") })
            var text = String(line.dropFirst(name.count + 1))
            if text.hasPrefix("\""), text.hasSuffix("\"") { text = String(text.dropFirst().dropLast()) }
            return text.replacingOccurrences(of: "\\\"", with: "\"")
        }

        let requirement = try value("LAUNCHER_REQUIREMENT")
            .replacingOccurrences(of: "$LAUNCHER_ID", with: try value("LAUNCHER_ID"))
            .replacingOccurrences(of: "$TEAM_ID", with: try value("TEAM_ID"))

        #expect(requirement == CodeRequirement.developerID(identifier: CodeRequirement.launcherIdentifier))
    }

    @Test func theRealCheckerPassesCodeThatMeetsTheRequirement() {
        #expect(SecCodeChecker().check(URL(fileURLWithPath: "/bin/ls"), requirement: "anchor apple") == .pass)
    }

    @Test func aRequirementThatDoesNotParseFails() {
        let result = SecCodeChecker().check(URL(fileURLWithPath: "/bin/ls"), requirement: "anchor nonsense (")

        #expect(result != .pass)
    }

    @Test func aMissingFileFails() {
        let result = SecCodeChecker().check(folder.file("missing"), requirement: "anchor apple")

        #expect(result != .pass)
    }

    @Test(arguments: [
        ("pass\n", CodeCheckResult.pass),
        ("pass", .pass),
        ("fail not signed by Mooring's developer\n", .fail("not signed by Mooring's developer")),
        ("fail", .fail("")),
    ])
    func theScenarioCheckerAnswersFromItsFile(text: String, expected: CodeCheckResult) throws {
        let answers = folder.url.appending(path: "answers", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: answers, withIntermediateDirectories: true)
        try text.write(to: answers.appending(path: "codecheck.txt"), atomically: true, encoding: .utf8)

        let result = ScenarioCodeChecker(scenario: folder.url).check(URL(fileURLWithPath: "/bin/ls"), requirement: "x")

        #expect(result == expected)
    }

    @Test func theScenarioCheckerFailsWithoutAnAnswer() {
        let result = ScenarioCodeChecker(scenario: folder.url).check(URL(fileURLWithPath: "/bin/ls"), requirement: "x")

        #expect(result == .fail("no answer in answers/codecheck.txt"))
    }
}
