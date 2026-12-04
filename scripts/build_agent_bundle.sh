#!/bin/bash
# Builds the agent Tether.app carries: a standalone Python (python-build-standalone, pinned and
# checked by sha256) with the agent and its locked dependencies installed into it, and
# bin/tether and bin/wm, which `~/.local/bin/tether` and `wm` link to.
#
#   scripts/build_agent_bundle.sh <out dir>
#
# The tarball is downloaded once into mac/build/cache. The dependencies come from PyPI as
# wheels at the versions agent/uv.lock pins. Every .pyc is compiled here: the bundle is signed
# and read-only, so the agent runs with -B and never writes one.
set -Eeuo pipefail

PBS_RELEASE=20261201
PBS_NAME="cpython-3.13.18+${PBS_RELEASE}-aarch64-apple-darwin-install_only_stripped.tar.gz"
PBS_SHA256=268742d897c489ab565f7d6d00079ddf27cf5960abae4901dfb9abe51a774474
PBS_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_RELEASE}/${PBS_NAME/+/%2B}"
PY_MINOR=3.13

ROOT=$(cd "$(dirname "$0")/.." && pwd)
CACHE="$ROOT/mac/build/cache"

die() {
    echo "build_agent_bundle: $*" >&2
    exit 1
}

[ $# -eq 1 ] || die "usage: scripts/build_agent_bundle.sh <out dir>"
OUT=$1
[ "$(uname -m)" = arm64 ] || die "the bundled agent is built on Apple silicon only"

mkdir -p "$CACHE"
TARBALL="$CACHE/$PBS_NAME"
if [ ! -f "$TARBALL" ]; then
    curl -fsSL --retry 3 -o "$TARBALL.part" "$PBS_URL" || die "download failed: $PBS_URL"
    mv "$TARBALL.part" "$TARBALL"
fi
echo "$PBS_SHA256  $TARBALL" | shasum -a 256 -c --status || {
    rm -f "$TARBALL"
    die "sha256 mismatch for $PBS_NAME (removed; run again to download it anew)"
}

rm -rf "$OUT"
mkdir -p "$OUT"
tar -xzf "$TARBALL" -C "$OUT"
PY="$OUT/python/bin/python3"
LIB="$OUT/python/lib/python$PY_MINOR"

# The locked runtime dependencies, then the agent itself without resolving again.
REQS=$(mktemp)
trap 'rm -f "$REQS"' EXIT
(cd "$ROOT/agent" && uv export --frozen --no-dev --no-emit-project --no-hashes --quiet) > "$REQS"
"$PY" -I -m pip install --quiet --no-cache-dir --disable-pip-version-check --no-warn-script-location \
    --only-binary :all: -r "$REQS"
"$PY" -I -m pip install --quiet --no-cache-dir --disable-pip-version-check --no-warn-script-location \
    --no-deps "$ROOT/agent"
"$PY" -I -m pip uninstall --quiet --yes pip

# What the agent never uses: tests, Tk, IDLE, dbm, the installers, the headers and pip's own
# tether and wm scripts, whose shebang names this build folder. python3 is
# linked statically, so libpython is only for embedding.
rm -rf "$LIB/test" "$LIB/idlelib" "$LIB/tkinter" "$LIB/turtledemo" "$LIB/ensurepip" \
    "$LIB/pydoc_data" "$LIB/lib2to3" "$LIB/turtle.py" "$LIB"/config-* \
    "$LIB/lib-dynload"/_tkinter.* "$OUT/python/include" "$OUT/python/share" \
    "$OUT/python/lib"/tcl* "$OUT/python/lib"/tk* "$OUT/python/lib"/itcl* "$OUT/python/lib"/thread* \
    "$OUT/python/lib/pkgconfig" "$OUT/python/bin"/idle* "$OUT/python/bin"/pydoc* \
    "$OUT/python/lib"/libpython* "$OUT/python/lib"/libtcl* "$LIB/lib-dynload"/_dbm.* "$LIB/dbm" \
    "$OUT/python/bin"/pip* "$OUT/python/bin/python$PY_MINOR-config" "$OUT/python/bin/python3-config" \
    "$OUT/python/bin/tether" "$OUT/python/bin/wm"
find "$OUT/python" -name __pycache__ -type d -prune -exec rm -rf {} +
"$PY" -I -m compileall -q -j 0 --invalidation-mode unchecked-hash "$OUT/python/lib" >/dev/null

mkdir -p "$OUT/bin"
cat > "$OUT/bin/tether.py" <<'EOF'
import os
import sys

from wm_agent.cli import main

# The path the owner typed, as a console script would have it: the watchdog restarts itself
# and `tether run` compares paths with it.
sys.argv[0] = os.environ.pop("TETHER_ARGV0", sys.argv[0])
sys.exit(main())
EOF
cat > "$OUT/bin/tether" <<'EOF'
#!/bin/sh
# The agent on the Python next to it; ~/.local/bin/tether and wm link here.
here=$(dirname "$(/bin/realpath "$0")")
TETHER_ARGV0=$0 exec "$here/../python/bin/python3" -I -B "$here/tether.py" "$@"
EOF
chmod 755 "$OUT/bin/tether"
cp "$OUT/bin/tether" "$OUT/bin/wm"

"$OUT/bin/tether" --version
