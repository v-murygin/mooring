# mac

Mooring.app: a menu bar app that shows the state of this Mac's agent and sessions and controls the agent, the watchdog and the Mac's power settings. It reads and drives the `mooring` command-line tool through its `--json` output and does not talk to core itself.

| Part | What |
|---|---|
| `Mooring/` | the app: SwiftUI views and the app delegate |
| `WMKit/` | a Swift package with everything testable: the contract decoders, the `mooring` client, the logic behind each view, notifications, signing and update checks; also the `agent-launcher` executable |
| `Contract/` | JSON samples of what `mooring` prints; the Swift decoders and the agent's tests both read them |
| `Config/` | xcconfig files: bundle identifiers, signing, `MARKETING_VERSION` |
| `Design/AppIcon/chosen/` | the app icon sources: SVG, layers and the menu bar glyphs |

macOS 15 or later, Swift 6.

## Open

```sh
open mac/Mooring.xcodeproj
```

Do not leave the project open in Xcode while an agent or a script edits `mac/`: Xcode writes its own copy of the project file over outside changes.

## Test

The tests use fakes for `mooring`, `gh`, `hdiutil`, `spctl`, `ditto`, the code-signature checker and AppleScript. They never run the real ones, `launchctl` or `codesign`.

```sh
swift test --package-path mac/WMKit --scratch-path mac/build/spm
swift test --package-path mac/WMKit --scratch-path mac/build/spm --filter <Suite>
```

Warnings are errors in review:

```sh
swift build --package-path mac/WMKit --scratch-path mac/build/spm -Xswiftc -warnings-as-errors
```

## Build

A Debug build of the app. On Apple silicon its Embed Agent phase builds the agent the app carries (`scripts/build_agent_bundle.sh`): the first build, and every build after a change to the agent, its lock or the script, needs `uv` and the network: the pinned Python is downloaded once into `mac/build/cache`, and the locked wheels come from PyPI.

```sh
xcodebuild -project mac/Mooring.xcodeproj -scheme Mooring -configuration Debug \
  -derivedDataPath mac/build/dd build
```

The signed Release build without notarization:

```sh
scripts/build_mac_app.sh --preflight
```

It needs the team's Developer ID Application certificate in the login keychain. Output goes to `mac/build/`, which git ignores. Releases are described in [docs/release.md](../docs/release.md).

## Contract

`Contract/*.json` is the agreement between the agent and the app. When the agent's output changes, update the sample, the Swift decoder in `WMKit/Sources/WMKit/Contract/` and the agent's contract test together. See [docs/reference/protocol.md](../docs/reference/protocol.md).

## Layout

| Path | What |
|---|---|
| `Mooring/App/` | `MooringApp`, the app delegate, menu commands, the Dock menu, login item |
| `Mooring/Views/Menu/` | the menu bar content |
| `Mooring/Views/Settings/` | the settings tabs: General, Service, Agents (with a page per agent), Connection, Power, Tools, Diagnostics |
| `WMKit/Sources/WMKit/Client/` | how the app finds and runs `mooring` |
| `WMKit/Sources/WMKit/Contract/` | decoders for the `--json` answers |
| `WMKit/Sources/WMKit/Logic/` | view logic, tested without a UI |
| `WMKit/Sources/WMKit/Lid/` | the remote access scripts (`/etc/sudoers.d/mooring`) and the administrator prompt |
| `WMKit/Sources/WMKit/Update/` | the app's self-update |
| `WMKit/Sources/AgentLauncher/` | the signed launcher that starts the agent |
| `WMKit/Tests/WMKitTests/` | the Swift Testing suites |

## Related docs

- [docs/guides/mac-app.md](../docs/guides/mac-app.md) - using the app
- [docs/release.md](../docs/release.md) - signing, notarizing and releasing
- [docs/reference/cli.md](../docs/reference/cli.md) - the commands the app calls
