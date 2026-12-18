import Foundation
import Testing
import WMKit

struct AppEnvironmentTests {
    let home = URL(fileURLWithPath: "/Users/owner")

    @Test func aReleaseBuildIgnoresTheOverrides() {
        let suite = ThrowawayDefaults()
        suite.defaults.set("/tmp/wm-test/state", forKey: AppEnvironment.Argument.stateDir)
        suite.defaults.set("/tmp/wm-test/bin/wm", forKey: AppEnvironment.Argument.wmPath)
        suite.defaults.set("power", forKey: AppEnvironment.Argument.openSettings)

        let environment = AppEnvironment.resolve(defaults: suite.defaults, home: home, allowOverrides: false)

        let stateDir = URL(fileURLWithPath: "/Users/owner/.local/state/workflow-murygin", isDirectory: true)
        #expect(environment == .live(stateDir: stateDir))
        #expect(environment.registersLoginItem)
        #expect(environment.defaultsSuiteName == nil)
    }

    @Test func aReleaseBuildIgnoresTheBundlePath() {
        let suite = ThrowawayDefaults()
        suite.defaults.set("/tmp/wm-test/scenario/state", forKey: AppEnvironment.Argument.stateDir)
        suite.defaults.set("/tmp/wm-test/scenario/bin/wm", forKey: AppEnvironment.Argument.wmPath)
        suite.defaults.set("/Applications/Mooring.app", forKey: AppEnvironment.Argument.bundlePath)

        let environment = AppEnvironment.resolve(defaults: suite.defaults, home: home, allowOverrides: false)

        #expect(environment.bundleURL == Bundle.main.bundleURL)
        #expect(environment.scenarioDir == nil)
    }

    @Test func fixtureModeExposesTheScenarioFolder() {
        let suite = ThrowawayDefaults()
        suite.defaults.set("/tmp/wm-test/scenario/state", forKey: AppEnvironment.Argument.stateDir)
        suite.defaults.set("/tmp/wm-test/scenario/bin/wm", forKey: AppEnvironment.Argument.wmPath)

        let environment = AppEnvironment.resolve(defaults: suite.defaults, home: home, allowOverrides: true)

        #expect(environment.scenarioDir == URL(fileURLWithPath: "/tmp/wm-test/scenario", isDirectory: true))
        #expect(environment.bundleURL == Bundle.main.bundleURL)
    }

    @Test func fixtureModeTakesTheBundlePath() {
        let suite = ThrowawayDefaults()
        suite.defaults.set("/tmp/wm-test/scenario/state", forKey: AppEnvironment.Argument.stateDir)
        suite.defaults.set("/tmp/wm-test/scenario/bin/wm", forKey: AppEnvironment.Argument.wmPath)
        suite.defaults.set("~/Applications/Mooring.app", forKey: AppEnvironment.Argument.bundlePath)

        let environment = AppEnvironment.resolve(defaults: suite.defaults, home: home, allowOverrides: true)

        let expanded = ("~/Applications/Mooring.app" as NSString).expandingTildeInPath
        #expect(environment.bundleURL == URL(fileURLWithPath: expanded, isDirectory: true))
    }

    @Test func notConfiguredHasNoScenarioAndTheRealBundle() {
        let environment = AppEnvironment.notConfigured

        #expect(environment.scenarioDir == nil)
        #expect(environment.bundleURL == Bundle.main.bundleURL)
    }

    @Test func aDebugBuildWithBothOverridesIsFixtureMode() {
        let suite = ThrowawayDefaults()
        suite.defaults.set("/tmp/wm-test/state", forKey: AppEnvironment.Argument.stateDir)
        suite.defaults.set("/tmp/wm-test/bin/wm", forKey: AppEnvironment.Argument.wmPath)
        suite.defaults.set("power", forKey: AppEnvironment.Argument.openSettings)
        suite.defaults.set(true, forKey: AppEnvironment.Argument.openMenu)
        suite.defaults.set("light", forKey: AppEnvironment.Argument.appearance)

        let environment = AppEnvironment.resolve(defaults: suite.defaults, home: home, allowOverrides: true)

        let expected = AppEnvironment.Fixture(
            stateDir: URL(fileURLWithPath: "/tmp/wm-test/state", isDirectory: true),
            wm: URL(fileURLWithPath: "/tmp/wm-test/bin/wm", isDirectory: false),
            openSettings: .power,
            openMenu: true,
            appearance: .light
        )
        #expect(environment == .fixture(expected))
        #expect(!environment.registersLoginItem)
        #expect(environment.defaultsSuiteName == "com.murygin.workflow-murygin.app.fixture")
    }

    @Test func aFixtureWithoutExtrasOpensNothing() {
        let suite = ThrowawayDefaults()
        suite.defaults.set("/tmp/wm-test/state", forKey: AppEnvironment.Argument.stateDir)
        suite.defaults.set("/tmp/wm-test/bin/wm", forKey: AppEnvironment.Argument.wmPath)
        suite.defaults.set("no-such-tab", forKey: AppEnvironment.Argument.openSettings)
        suite.defaults.set("sepia", forKey: AppEnvironment.Argument.appearance)

        guard case .fixture(let fixture) = AppEnvironment.resolve(
            defaults: suite.defaults, home: home, allowOverrides: true
        ) else {
            Issue.record("expected fixture mode")
            return
        }
        #expect(fixture.openSettings == nil)
        #expect(!fixture.openMenu)
        #expect(fixture.appearance == nil)
    }

    @Test(arguments: [
        [String: String](),
        [AppEnvironment.Argument.stateDir: "/tmp/wm-test/state"],
        [AppEnvironment.Argument.wmPath: "/tmp/wm-test/bin/wm"],
        [AppEnvironment.Argument.stateDir: "", AppEnvironment.Argument.wmPath: "/tmp/wm-test/bin/wm"],
    ])
    func aDebugBuildWithOneOrNoneIsNotConfigured(values: [String: String]) {
        let suite = ThrowawayDefaults()
        for (key, value) in values {
            suite.defaults.set(value, forKey: key)
        }

        let environment = AppEnvironment.resolve(defaults: suite.defaults, home: home, allowOverrides: true)

        #expect(environment == .notConfigured)
        #expect(!environment.registersLoginItem)
    }
}
