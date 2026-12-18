#!/bin/bash
# Xcode's "Embed Agent" build phase: puts the agent bundle (scripts/build_agent_bundle.sh) into
# Mooring.app/Contents/Resources/agent and signs every Mach-O in it with the app's identity, before
# Xcode signs the app itself. The bundle is built again only when the agent, its lock or the build
# script change. An Intel build machine embeds nothing: the bundled agent is arm64 only.
set -Eeuo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
DEST="$TARGET_BUILD_DIR/$UNLOCALIZED_RESOURCES_FOLDER_PATH/agent"

if [ "$(uname -m)" != arm64 ]; then
    echo "warning: not embedding the agent: it is built on Apple silicon only"
    rm -rf "$DEST"
    exit 0
fi

CACHE="$ROOT/mac/build/agent-bundle"
KEY=$( (cat "$ROOT/scripts/build_agent_bundle.sh" "$ROOT/agent/uv.lock" "$ROOT/agent/pyproject.toml"
        find "$ROOT/agent/wm_agent" -type f ! -path '*/__pycache__/*' -print0 | sort -z | xargs -0 cat) \
       | shasum -a 256 | cut -d' ' -f1)
if [ "$(cat "$CACHE.key" 2>/dev/null)" != "$KEY" ]; then
    "$ROOT/scripts/build_agent_bundle.sh" "$CACHE"
    echo "$KEY" > "$CACHE.key"
fi

rm -rf "$DEST"
mkdir -p "$(dirname "$DEST")"
cp -R "$CACHE" "$DEST"

# The app's own identity; an ad hoc Debug build signs ad hoc and without the hardened runtime,
# whose library validation would refuse ad hoc libraries.
IDENTITY=${EXPANDED_CODE_SIGN_IDENTITY:--}
FLAGS=(--force --sign "$IDENTITY")
if [ "$IDENTITY" != "-" ]; then
    FLAGS+=(--options runtime)
    if [ "${CONFIGURATION:-}" = Release ]; then FLAGS+=(--timestamp); else FLAGS+=(--timestamp=none); fi
fi
find "$DEST" -type f -print0 | while IFS= read -r -d '' file; do
    if file -b "$file" | grep -q '^Mach-O'; then
        codesign "${FLAGS[@]}" "$file"
    fi
done
