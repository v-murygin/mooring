#!/bin/bash
# Builds, signs and notarizes the Mac app for a release tag, or checks the signed build only.
#
#   scripts/build_mac_app.sh <tag>        release: HEAD must be exactly <tag>; output in mac/build/release/
#   scripts/build_mac_app.sh --preflight  archive, export and signature checks only; nothing is
#                                         notarized or uploaded; output in mac/build/preflight/
#
# Needs the Developer ID Application certificate of team S5W3985ZD8 in the login keychain and,
# for a release, the notarytool keychain profile wm-notary.
set -Eeuo pipefail

TEAM_ID=S5W3985ZD8
NOTARY_PROFILE=wm-notary
SCHEME=Mooring
APP_NAME="Mooring"
VOLUME_NAME="Mooring"
RELEASE_REPO=v-murygin/mooring
LAUNCHER_ID=com.murygin.workflow-murygin.app.agent-launcher
# Developer ID Application of the team only: an Apple Development build of the same team fails it.
LAUNCHER_REQUIREMENT="anchor apple generic and identifier \"$LAUNCHER_ID\" and certificate 1[field.1.2.840.113635.100.6.2.6] exists and certificate leaf[field.1.2.840.113635.100.6.1.13] exists and certificate leaf[subject.OU] = \"$TEAM_ID\""
LSREGISTER=/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister

ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"

STEP="start"
trap 'echo "build_mac_app: failed during: $STEP" >&2' ERR

die() {
    echo "build_mac_app: $*" >&2
    exit 1
}

usage() {
    echo "usage: scripts/build_mac_app.sh <tag> | --preflight" >&2
    echo "  <tag>        a release tag vX.Y.Z; HEAD must be exactly that tag" >&2
    echo "  --preflight  archive, export and signature checks only, without notarization" >&2
    exit 2
}

step() {
    STEP=$1
    echo "==> $1"
}

marketing_version() {
    sed -n 's/^[[:space:]]*MARKETING_VERSION[[:space:]]*=[[:space:]]*\([^[:space:]]*\)[[:space:]]*$/\1/p' \
        mac/Config/Version.xcconfig
}

# The version in <component>/pyproject.toml.
component_version() {
    sed -n 's/^version = "\(.*\)"$/\1/p' "$1/pyproject.toml"
}

# xcodebuild registers every app it builds with LaunchServices; a build copy must not take the
# wm-murygin:// links or a Spotlight hit from the app in /Applications.
forget_build_copies() {
    [ -d "${WORK:-}" ] || return 0
    find "$WORK" -name '*.app' -type d -prune -print 2>/dev/null | while IFS= read -r app; do
        "$LSREGISTER" -u "$app" >/dev/null 2>&1 || true
    done
}

case "${1:-}" in
    --preflight)
        [ $# -eq 1 ] || usage
        MODE=preflight
        TAG=""
        ;;
    v*)
        [ $# -eq 1 ] || usage
        MODE=release
        TAG=$1
        ;;
    *)
        usage
        ;;
esac

OUT="$ROOT/mac/build/$MODE"
# Spotlight skips a folder named *.noindex, so the build copies of the app stay out of its results.
WORK="$OUT/work.noindex"
VERSION=$(marketing_version)
[ -n "$VERSION" ] || die "mac/Config/Version.xcconfig sets no MARKETING_VERSION"

step "Checks"
if [ "$MODE" = release ]; then
    [[ $TAG =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "'$TAG' is not a release tag (vX.Y.Z)"
    TAG_SHA=$(git rev-parse -q --verify "refs/tags/$TAG^{commit}") \
        || die "there is no tag $TAG in this repository"
    HEAD_SHA=$(git rev-parse HEAD)
    [ "$HEAD_SHA" = "$TAG_SHA" ] \
        || die "HEAD is ${HEAD_SHA:0:7}, not $TAG (${TAG_SHA:0:7}) - check out the tag first"
    DIRTY=$(git status --porcelain)
    [ -z "$DIRTY" ] || die "the work tree has changes - commit or remove them first:
$DIRTY"
    [ "$TAG" = "v$VERSION" ] \
        || die "the tag $TAG does not match MARKETING_VERSION $VERSION in mac/Config/Version.xcconfig"
    for component in agent core panel telegram; do
        COMPONENT_VERSION=$(component_version "$component")
        [ "$COMPONENT_VERSION" = "$VERSION" ] \
            || die "$component/pyproject.toml says version '$COMPONENT_VERSION', not $VERSION"
    done
    BUILD_NUMBER=$(git rev-list --count "$TAG")
else
    BUILD_NUMBER=$(git rev-list --count HEAD)
fi

IDENTITY=$(security find-identity -v -p codesigning \
    | sed -n "s/^ *[0-9]*) \([0-9A-F]\{40\}\) \"Developer ID Application: .* ($TEAM_ID)\"$/\1/p" \
    | head -n 1)
[ -n "$IDENTITY" ] \
    || die "no valid 'Developer ID Application' certificate of team $TEAM_ID in the keychain"

if [ "$MODE" = release ]; then
    xcrun notarytool history --keychain-profile "$NOTARY_PROFILE" >/dev/null 2>&1 \
        || die "the notarytool profile $NOTARY_PROFILE is missing or cannot sign in; make it once with:
  xcrun notarytool store-credentials $NOTARY_PROFILE --key <AuthKey .p8 path> --key-id <key id> --issuer <issuer id>"
fi

echo "version $VERSION, build $BUILD_NUMBER, mode $MODE"
forget_build_copies
rm -rf "$OUT"
mkdir -p "$WORK"
trap forget_build_copies EXIT

step "Archive"
ARCHIVE="$WORK/$SCHEME.xcarchive"
if ! xcodebuild -project mac/Mooring.xcodeproj -scheme "$SCHEME" -configuration Release \
        -destination 'generic/platform=macOS' -derivedDataPath "$WORK/dd" \
        -archivePath "$ARCHIVE" archive CURRENT_PROJECT_VERSION="$BUILD_NUMBER" \
        >"$WORK/archive.log" 2>&1; then
    tail -n 40 "$WORK/archive.log" >&2
    die "the archive failed - full log: $WORK/archive.log"
fi

step "Export"
cat >"$WORK/ExportOptions.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>method</key><string>developer-id</string>
  <key>teamID</key><string>$TEAM_ID</string>
  <key>signingStyle</key><string>manual</string>
  <key>signingCertificate</key><string>Developer ID Application</string>
</dict>
</plist>
PLIST
if ! xcodebuild -exportArchive -archivePath "$ARCHIVE" -exportOptionsPlist "$WORK/ExportOptions.plist" \
        -exportPath "$WORK/export" >"$WORK/export.log" 2>&1; then
    tail -n 40 "$WORK/export.log" >&2
    die "the export failed - full log: $WORK/export.log"
fi
forget_build_copies
rm -rf "$WORK/dd"
APP="$WORK/export/$APP_NAME.app"
[ -d "$APP" ] || die "the export made no '$APP_NAME.app' in $WORK/export"

step "Signature"
codesign --verify --deep --strict --verbose=2 "$APP" \
    || die "codesign --verify --deep --strict refused $APP"
SIGNATURE=$(codesign -dv --verbose=2 "$APP" 2>&1)
SIGNED_TEAM=$(sed -n 's/^TeamIdentifier=//p' <<<"$SIGNATURE")
[ "$SIGNED_TEAM" = "$TEAM_ID" ] || die "the app is signed by team '$SIGNED_TEAM', not $TEAM_ID"
grep -q '^Authority=Developer ID Application: ' <<<"$SIGNATURE" \
    || die "the app is not signed with a Developer ID Application certificate"
grep -q '^CodeDirectory .*flags=.*runtime' <<<"$SIGNATURE" \
    || die "the app is signed without the hardened runtime, which notarization requires"
PLIST_VERSION=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$APP/Contents/Info.plist")
PLIST_BUILD=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleVersion' "$APP/Contents/Info.plist")
[ "$PLIST_VERSION" = "$VERSION" ] || die "the app says version $PLIST_VERSION, not $VERSION"
[ "$PLIST_BUILD" = "$BUILD_NUMBER" ] || die "the app says build $PLIST_BUILD, not $BUILD_NUMBER"
echo "signed by team $SIGNED_TEAM, Developer ID, hardened runtime, version $PLIST_VERSION ($PLIST_BUILD)"

step "Launcher signature"
LAUNCHER="$APP/Contents/MacOS/agent-launcher"
[ -x "$LAUNCHER" ] || die "the app has no launcher at $LAUNCHER"
LAUNCHER_SIGNATURE=$(codesign -dv --verbose=2 "$LAUNCHER" 2>&1)
grep -qx "Identifier=$LAUNCHER_ID" <<<"$LAUNCHER_SIGNATURE" \
    || die "the launcher is not signed with the identifier $LAUNCHER_ID"
grep -qx "TeamIdentifier=$TEAM_ID" <<<"$LAUNCHER_SIGNATURE" \
    || die "the launcher is not signed by team $TEAM_ID"
grep -q '^CodeDirectory .*flags=.*runtime' <<<"$LAUNCHER_SIGNATURE" \
    || die "the launcher is signed without the hardened runtime"
grep -q '^Timestamp=' <<<"$LAUNCHER_SIGNATURE" \
    || die "the launcher signature has no secure timestamp"
LAUNCHER_ENTITLEMENTS=$(codesign -d --entitlements - --xml "$LAUNCHER" 2>/dev/null)
[[ $LAUNCHER_ENTITLEMENTS != *"<key>"* ]] \
    || die "the launcher is signed with entitlements; it must have none"
codesign --verify --strict -R="$LAUNCHER_REQUIREMENT" "$LAUNCHER" \
    || die "the launcher does not satisfy: $LAUNCHER_REQUIREMENT"
echo "launcher $LAUNCHER_ID: team $TEAM_ID, Developer ID requirement satisfied"

step "Agent signature"
AGENT="$APP/Contents/Resources/agent"
[ -x "$AGENT/bin/mooring" ] || die "the app carries no agent at $AGENT (build on Apple silicon)"
BINARIES=0
while IFS= read -r -d '' file; do
    file -b "$file" | grep -q '^Mach-O' || continue
    SIGNATURE=$(codesign -dv --verbose=2 "$file" 2>&1)
    grep -qx "TeamIdentifier=$TEAM_ID" <<<"$SIGNATURE" || die "not signed by team $TEAM_ID: $file"
    grep -q '^CodeDirectory .*flags=.*runtime' <<<"$SIGNATURE" || die "no hardened runtime: $file"
    grep -q '^Timestamp=' <<<"$SIGNATURE" || die "no secure timestamp: $file"
    BINARIES=$((BINARIES + 1))
done < <(find "$AGENT" -type f -print0)
AGENT_VERSION=$("$AGENT/bin/mooring" --version) || die "the built-in agent does not start"
[ "$AGENT_VERSION" = "mooring $VERSION" ] || die "the built-in agent says '$AGENT_VERSION', expected mooring $VERSION"
echo "agent: $AGENT_VERSION, $BINARIES binaries signed by team $TEAM_ID with the hardened runtime"

if [ "$MODE" = preflight ]; then
    echo "Preflight passed. Nothing was notarized or uploaded."
    echo "App: $APP"
    exit 0
fi

# Submits one file and waits. The final "  status: <X>" line, printed after "Processing complete",
# is what counts, whatever notarytool's exit code; while waiting it prints only "Current status: ...".
notarize() {
    local file=$1 log id status rc=0
    log="$WORK/notarize-$(basename "$file").log"
    xcrun notarytool submit "$file" --keychain-profile "$NOTARY_PROFILE" --wait >"$log" 2>&1 || rc=$?
    cat "$log"
    status=$(sed -n 's/^ *status: *//p' "$log" | tail -n 1)
    [ "$status" = Accepted ] && return 0
    id=$(sed -n 's/^ *id: //p' "$log" | head -n 1)
    [ -n "$id" ] || die "notarytool could not submit $(basename "$file") (exit $rc) - full log: $log"
    case "$status" in
        Invalid | Rejected)
            die "Apple did not accept $(basename "$file") (status $status); read why with:
  xcrun notarytool log $id --keychain-profile $NOTARY_PROFILE"
            ;;
    esac
    die "the wait for $(basename "$file") ended before Apple answered (exit $rc); wait again with:
  xcrun notarytool wait $id --keychain-profile $NOTARY_PROFILE
then run this script again"
}

staple() {
    xcrun stapler staple "$1" || die "stapler could not staple $(basename "$1")"
}

step "Notarize the app"
ditto -c -k --keepParent "$APP" "$WORK/$SCHEME.zip"
notarize "$WORK/$SCHEME.zip"
staple "$APP"

step "Disk image"
DMG_NAME="Mooring-$VERSION.dmg"
DMG="$OUT/$DMG_NAME"
mkdir "$WORK/dmg"
ditto "$APP" "$WORK/dmg/$APP_NAME.app"
ln -s /Applications "$WORK/dmg/Applications"
hdiutil create -volname "$VOLUME_NAME" -srcfolder "$WORK/dmg" -format UDZO "$DMG"
"$LSREGISTER" -u "$WORK/dmg/$APP_NAME.app" >/dev/null 2>&1 || true
rm -rf "$WORK/dmg"
codesign --sign "$IDENTITY" --timestamp "$DMG"

step "Notarize the disk image"
notarize "$DMG"
staple "$DMG"

step "Gatekeeper"
DMG_CHECK=$(spctl -a -vv -t open --context context:primary-signature "$DMG" 2>&1) \
    || die "Gatekeeper refused the disk image:
$DMG_CHECK"
echo "$DMG_CHECK"
grep -q 'source=Notarized Developer ID' <<<"$DMG_CHECK" \
    || die "Gatekeeper does not see the disk image as Notarized Developer ID"
APP_CHECK=$(spctl -a -vv -t exec "$APP" 2>&1) || die "Gatekeeper refused the app:
$APP_CHECK"
echo "$APP_CHECK"
grep -q 'source=Notarized Developer ID' <<<"$APP_CHECK" \
    || die "Gatekeeper does not see the app as Notarized Developer ID"

step "Checksum"
# The file names the disk image without a folder, so `shasum -a 256 -c` works in the download folder.
(cd "$OUT" && shasum -a 256 "$DMG_NAME" >"$DMG_NAME.sha256" && shasum -a 256 -c "$DMG_NAME.sha256")

STEP="done"
echo
echo "Built and notarized: $DMG"
echo "Publish it with:"
echo "  gh release create $TAG -R $RELEASE_REPO --verify-tag --latest --title \"$TAG\" --notes-file <notes>" \
    "\"$DMG\" \"$DMG.sha256\""
