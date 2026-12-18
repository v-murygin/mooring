# Release

The one procedure for shipping a version: core, panel, telegram, the agent on each Mac and the Mac app, all with the same version number. First-time server setup is [deploy.md](deploy.md); every environment variable is in [reference/configuration.md](reference/configuration.md).

A release goes out in this order. Each step names its check.

1. [Verify](#1-verify)
2. [Release commit](#2-release-commit)
3. [Publish](#3-publish)
4. [Deploy](#4-deploy)
5. [Update the Macs](#5-update-the-macs)
6. [Build the Mac app](#6-build-the-mac-app)
7. [Publish the GitHub release](#7-publish-the-github-release)
8. [Checks after a release](#8-checks-after-a-release)

## Versions move together

Five version numbers are always equal: `version` in the four `pyproject.toml` files (`core`, `agent`, `panel`, `telegram`) and `MARKETING_VERSION` in [mac/Config/Version.xcconfig](../mac/Config/Version.xcconfig). [tests/test_versions.py](../tests/test_versions.py) fails while they differ, and the Mac app build refuses a tag that does not match them.

Database changes ship only as additive, idempotent statements appended to [db/schema.sql](../db/schema.sql), safe to apply twice over production data. Core applies the schema when it starts.

## Once per MacBook

The Mac app is built, signed and notarized on a MacBook with Xcode (a Mac that only runs the agent never needs Xcode). It needs:

- The `Developer ID Application` certificate of team `S5W3985ZD8` in the login keychain; `security find-identity -v -p codesigning` lists it.
  The team id is also pinned in `mac/Config/Signing.xcconfig`, `scripts/build_mac_app.sh`, the app's and the agent's launcher code requirement and `tests/test_versions.py`; a fork that signs with its own Developer ID changes all of them together.
- The notarytool profile `wm-notary` in the login keychain, made from an App Store Connect API key:

```bash
xcrun notarytool store-credentials wm-notary --key <AuthKey .p8 path> --key-id <key id> --issuer <issuer id>
```

`xcrun notarytool history --keychain-profile wm-notary` proves the profile signs in. Nothing secret is in the repo or the script.

The keychain cannot be read while the Mac's screen is locked, so the notary profile fails to sign in. Unlock the screen and keep it unlocked for the build.

## 1. Verify

Run each component's tests on the release candidate, with throwaway test resources only. The commands are in each component README; the test database is in [development.md](development.md#the-test-database). In short:

- core, agent, telegram and panel: `uv run pytest` in each folder (core and the agent's integration tests need `WM_TEST_DSN`);
- web: `npx vitest run`, `npx tsc -b --force` and `npx oxlint` in `panel/web`, and a production `npm run build`;
- the guards: `uv run --with pytest pytest tests/ -q`;
- `uv run ruff check` in each Python component;
- Swift: `swift test --package-path mac/WMKit --scratch-path mac/build/release-spm`.

## 2. Release commit

On `develop`, in one commit:

1. Set `version` in the four `pyproject.toml` files and `MARKETING_VERSION` in `mac/Config/Version.xcconfig` to the new number.
2. Run `uv lock` in `core`, `agent`, `panel` and `telegram`.
3. `uv run --with pytest pytest tests/test_versions.py -q` passes, and `cd agent && uv run mooring --version` prints the new version.
4. Commit with the message `Release X.Y.Z`. A commit message carries no AI attribution line.
5. Before tagging, on the release commit: `scripts/build_mac_app.sh --preflight`. It archives the Release build, exports it with the Developer ID, runs `codesign --verify --deep --strict` and checks the Team ID, the Developer ID authority, the hardened runtime and the version in the bundle. Output goes to `mac/build/preflight/`; nothing is notarized or uploaded.

## 3. Publish

Never switch the local checkout to `main`. Move `main` to the release commit with a fast-forward push, then tag it:

```bash
git push origin develop
git push origin develop:main          # refused unless it is a fast-forward; never force it
git tag -a vX.Y.Z -m "Mooring X.Y.Z" develop
git push origin vX.Y.Z
```

Coolify builds from `main`, and the docs on GitHub's default branch change at this step.

## 4. Deploy

If the install line changed, set `WM_AGENT_INSTALL` on the panel to the new tag first: `git+https://github.com/v-murygin/mooring.git@vX.Y.Z#subdirectory=agent`. The Add machine dialog hands out this line.

Deploy by hand in Coolify, one app at a time, in this order: **core, panel, telegram**. Core goes first because it applies the schema at start; a panel one version behind a new core only lacks the new screens. Telegram logs a few `poll error: HTTPError` lines while its rolling swap runs (two pollers briefly overlap); they stop by themselves.

Checks:

- `curl -sS https://<your host>/api/health` answers 200 with `"db": "ok"` (a 526 means the DNS record is missing, see [deploy.md](deploy.md#3-applications));
- `/` answers 302 to the Access login;
- the three apps are `running:healthy` in Coolify;
- the panel log shows `agent channel attached` for each online machine;
- core has `WM_SECRET_KEY` set (without it everything works except a bot token saved in the panel);
- the bot's command menu is registered (`getMyCommands` for your chat); registration retries after 5 s, 30 s, then every 5 minutes.

## 5. Update the Macs

Until a Mac's agent is updated, the version gate applies to it.

- **Built-in agent** (Apple silicon with the app): installing the new Mooring.app (step 7) updates it, and the first launch restarts it; the watchdog's Update refuses it.
- **With the watchdog** (a uv install): Machines > the machine's Watchdog section > Tag `vX.Y.Z` > Update, or Update on the machine's Telegram card. Only release tags are accepted. The watchdog installs from the source the agent was installed from, restarts the agent, reports the result and re-executes itself on the new code.
- **Without it:** `uv tool install --force '<WM_AGENT_INSTALL>'`, then `mooring install`. Keep the quotes in zsh. `--force` is always needed because the old and the new distribution share an entry point.

The watchdog's Update does not re-render the LaunchAgents. After the app is installed (below), run Settings > Service > Repair install > Repair once on each Mac.

## 6. Build the Mac app

The build needs HEAD to be exactly the tag, with a clean tree, so build in a detached worktree and leave your checkout alone:

```bash
git worktree add --detach .worktrees/release-X.Y.Z vX.Y.Z
cd .worktrees/release-X.Y.Z
scripts/build_mac_app.sh vX.Y.Z
```

The release build, with the notary profile available and the screen unlocked:

1. Refuses unless HEAD is exactly the tag, the tree is clean, and the tag is `v` plus `MARKETING_VERSION`, which equals the version in each of the four `pyproject.toml` files (it names the one that differs). `CURRENT_PROJECT_VERSION` is the number of commits on the tag.
2. `xcodebuild archive` (Release), then `-exportArchive` with method `developer-id`. The archive's Embed Agent phase (`scripts/embed_agent_bundle.sh`, Apple silicon only) puts the agent into `Contents/Resources/agent`: `scripts/build_agent_bundle.sh` downloads the pinned python-build-standalone Python 3.13 once into `mac/build/cache` and checks its sha256, installs the dependencies at the versions `agent/uv.lock` pins and the agent itself, trims what the agent never uses and compiles every `.pyc`. Each Mach-O in it is signed with the Developer ID, the hardened runtime and a timestamp before Xcode signs the app. The bundle is rebuilt only when the agent, its lock or the script change. To move to a newer Python, change `PBS_RELEASE`, `PBS_NAME` and `PBS_SHA256` in that script together.
3. `codesign --verify --deep --strict` and the Team ID check, the launcher's signature, and every binary of the built-in agent: signed by the team, with the hardened runtime and a timestamp; the agent must start and say this version.
4. Notarizes the app (`ditto` zip, `xcrun notarytool submit --keychain-profile wm-notary --wait`) and staples it, so a copy taken out of the disk image opens offline too.
5. Builds `Mooring-<version>.dmg` with `hdiutil create ... -format UDZO` (the app and an Applications link), signs it with the Developer ID, notarizes and staples it. On macOS 27 `hdiutil` prints a deprecation warning that names `diskutil image create`; it is expected, and `hdiutil` stays because it is the path measured end to end through notarization and Gatekeeper.
6. `spctl` must say `source=Notarized Developer ID` for the disk image (`-t open --context context:primary-signature`) and the app (`-t exec`).
7. Writes `Mooring-<version>.dmg.sha256`, which names the file without a folder, so `shasum -a 256 -c` works in the download folder.
8. Prints the `gh release create` line; it publishes nothing itself.

Each submission takes about a minute. On a failure the script names the step and why. For a notarization Apple did not accept it prints the `xcrun notarytool log <id> --keychain-profile wm-notary` line that shows the reason; a wait that ended before Apple finished prints `xcrun notarytool wait <id> --keychain-profile wm-notary`. Build copies of the app are unregistered from LaunchServices, so they never take the `wm-murygin://` links from the installed app. Output is in `mac/build/release/`.

## 7. Publish the GitHub release

```bash
gh release create vX.Y.Z -R v-murygin/mooring --verify-tag --latest --title "vX.Y.Z" \
  --notes-file <notes> mac/build/release/Mooring-X.Y.Z.dmg mac/build/release/Mooring-X.Y.Z.dmg.sha256
```

- The release carries exactly two assets, `Mooring-<version>.dmg` and `Mooring-<version>.dmg.sha256`; the app's own update looks for those names.
- The newest release is created with `--latest`. A back-port of an older version uses `--latest=false`, because the app reads the repository's Latest release.
- The notes say what changed and how to install, and carry no secrets.

Remove the build worktree when the release is out: `git worktree remove .worktrees/release-X.Y.Z`.

## 8. Checks after a release

The server checks of step 4 are the first half. The rest needs a person at a device:

- **Each Mac:** the agent is updated, the app is installed from the release, and Repair install ran once. `mooring --version` prints the new version, the panel shows the Mac online with that version, `tmux -L wm ls` lists the same sessions as before, and `mooring doctor` is clean.
- **The app on a Mac:** notifications are allowed and Open at login is approved. After Update Login Items, System Settings shows one Mooring item with both jobs. A protected folder's prompt names Mooring, and Quit leaves the agent running.
- **Update from the app:** Settings > General finds the new release, and the download passes `spctl -a -vv -t exec /Applications/Mooring.app` with `source=Notarized Developer ID`.
- **Panel push:** on the iPhone, open the panel from its Home Screen icon, Settings > "Push notifications on this device" > Allow, then "Send a test".
- **Telegram:** a watchdog Update from the panel shows one message edited from "Updating" to "updated".
- **Access:** sign in once from a private window; a login method you rely on still works.
