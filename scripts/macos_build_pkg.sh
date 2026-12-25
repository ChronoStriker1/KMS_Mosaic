#!/usr/bin/env bash
# Build inside a Linux container on macOS and produce a Slackware-style .txz
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DIST_DIR="$ROOT_DIR/dist"
mkdir -p "$DIST_DIR"
VERSION_FILE="$ROOT_DIR/VERSION"

if [[ ! -f "$VERSION_FILE" ]]; then
  echo "Missing VERSION file at $VERSION_FILE"
  exit 1
fi

# Base image can be overridden; Debian trixie provides libmpv 0.40 for VA-API zero-copy
BASE_IMAGE="${BASE_IMAGE:-debian:trixie}"
# Allow forcing target architecture; default to linux/amd64 so binaries run on typical Unraid servers
DOCKER_PLATFORM="${DOCKER_PLATFORM:-linux/amd64}"

cat >"$ROOT_DIR/scripts/_container_build.sh" <<'EOS'
#!/usr/bin/env bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
  build-essential pkg-config binutils file binutils-aarch64-linux-gnu \
  libdrm-dev libgbm-dev libegl1-mesa-dev libgles2-mesa-dev \
  libmpv-dev libvterm-dev libfreetype6-dev libfontconfig1-dev \
  ca-certificates curl meson ninja-build \
  libx11-dev libxext-dev libxfixes-dev libx11-xcb-dev libxcb-dri3-dev libwayland-dev

LIBVA_VERSION=2.24.1
LIBVA_SHA256=0b4a3649ee8d683b9cce2ef094df4fb039d276c0cef7e49337c43d3b297b9f42
LIBVA_BUILD=/tmp/libva-build
rm -rf "$LIBVA_BUILD"
mkdir -p "$LIBVA_BUILD"
curl -fsSL -o "$LIBVA_BUILD/libva.tar.gz" "https://github.com/intel/libva/archive/refs/tags/${LIBVA_VERSION}.tar.gz"
echo "$LIBVA_SHA256  $LIBVA_BUILD/libva.tar.gz" | sha256sum -c -
tar -C "$LIBVA_BUILD" -xzf "$LIBVA_BUILD/libva.tar.gz"
meson setup "$LIBVA_BUILD/build" "$LIBVA_BUILD/libva-${LIBVA_VERSION}" --prefix=/usr --libdir=lib \
  -Ddriverdir="/usr/lib64/dri:/usr/lib/$(gcc -dumpmachine)/dri" -Dwith_glx=no
ninja -C "$LIBVA_BUILD/build"

cd /work
# Force a clean rebuild to avoid stale cross-arch artifacts
rm -f ./kms_mosaic || true
make clean || true
make -B

echo "Build machine arch: $(uname -m)"
echo "Built binary info:"
BIN_INFO=$(file -b ./kms_mosaic || true)
echo "$BIN_INFO"
ldd ./kms_mosaic || true

# Optionally strip to reduce size (non-fatal if strip unavailable)
# Optional stripping; default off to preserve symbols for debugging
if [ "${STRIP_BIN:-0}" = "1" ]; then
  if command -v strip >/dev/null 2>&1; then
    # Try native strip first
    strip -s ./kms_mosaic || true
    # If it's an aarch64 binary and native strip failed, try cross-strip
    if echo "$BIN_INFO" | grep -qi 'aarch64'; then
      if command -v aarch64-linux-gnu-strip >/dev/null 2>&1; then
        aarch64-linux-gnu-strip -s ./kms_mosaic || true
      fi
    fi
  fi
else
  echo "Skipping strip to preserve symbols (set STRIP_BIN=1 to enable)."
fi

# Stage package root
PKGROOT=/tmp/kms_mosaic_pkgroot
rm -rf "$PKGROOT"
mkdir -p "$PKGROOT/usr/local/bin" "$PKGROOT/usr/local/share/doc/kms_mosaic" "$PKGROOT/install"
install -m0755 ./kms_mosaic "$PKGROOT/usr/local/bin/kms_mosaic.bin"
install -m0644 ./README.md "$PKGROOT/usr/local/share/doc/kms_mosaic/"
mkdir -p "$PKGROOT/usr/local/share/kms_mosaic/fonts"
install -m0644 ./fonts/Tiny5Mono.bdf ./fonts/OFL.txt "$PKGROOT/usr/local/share/kms_mosaic/fonts/"

# Collect and bundle non-core shared libraries next to the binary
LIBDIR="$PKGROOT/usr/local/lib/kms_mosaic"
mkdir -p "$LIBDIR"
exclude_lib() {
  case "$(basename "$1")" in
    linux-vdso.so.*|ld-linux*.so*|ld-musl*.so*) return 0 ;;
    libc.so.*|libm.so.*|libdl.so.*|librt.so.*|libpthread.so.*|libgcc_s.so.*|libstdc++.so.*) return 0 ;;
    # Keep the KMS/DRM/GLVND/Mesa-facing stack from Unraid so packaged
    # libraries do not shadow the host GPU driver after OS upgrades.
    libdrm*.so.*|libgbm.so.*|libEGL*.so.*|libGLESv2.so.*|libGL*.so.*|libOpenGL.so.*|libgallium*.so.*) return 0 ;;
    libX11*.so.*|libXau.so.*|libXdmcp.so.*|libXext.so.*|libxcb*.so.*|libwayland*.so.*|libxshmfence.so.*|libpciaccess.so.*) return 0 ;;
    libLLVM*.so.*|libSPIRV*.so.*|libsensors.so.*|libelf.so.*|libedit.so.*) return 0 ;;
    libexpat.so.*|libz.so.*|libzstd.so.*|liblzma.so.*|libbz2.so.*|libffi.so.*|libncursesw.so.*|libtinfo.so.*) return 0 ;;
  esac
  return 1
}

bundle_one() {
  local so="$1"
  [ -z "$so" ] && return 0
  [ ! -e "$so" ] && return 0
  if exclude_lib "$so"; then return 0; fi
  local base="$(basename "$so")"
  cp -L "$so" "$LIBDIR/$base" || true
}

if command -v ldd >/dev/null 2>&1; then
  echo "Bundling shared libraries recursively into $LIBDIR"
  declare -A seen=()
  queue=()
  direct=()
  while read -r line; do
    so="$(echo "$line" | awk '/=>/ {print $3} !/=>/ {print $1}')"
    [ "$so" = "not" ] && so=""
    if [ -n "$so" ]; then
      queue+=("$so")
      direct+=("$so")
    fi
  done < <(ldd ./kms_mosaic)

  for so in "${direct[@]}"; do
    bundle_one "$so"
  done

  idx=0
  while [ "$idx" -lt "${#queue[@]}" ]; do
    so="${queue[$idx]}"
    idx=$((idx + 1))
    [ -z "$so" ] && continue
    [ ! -e "$so" ] && continue
    if exclude_lib "$so"; then continue; fi
    if [ -n "${seen[$so]:-}" ]; then continue; fi
    seen["$so"]=1
    if ! file -b "$so" | grep -q 'ELF'; then continue; fi
    bundle_one "$so"
    while read -r line; do
      dep="$(echo "$line" | awk '/=>/ {print $3} !/=>/ {print $1}')"
      [ "$dep" = "not" ] && dep=""
      [ -n "$dep" ] && queue+=("$dep")
    done < <(timeout 5s ldd "$so" 2>/dev/null || true)
  done
fi

# Guarantee the two primary non-system runtime libs are present even if the
# recursive walk misses them due to loader output differences.
for needed in libmpv.so.2 libvterm.so.0; do
  if [ ! -e "$LIBDIR/$needed" ] && command -v ldconfig >/dev/null 2>&1; then
    found="$(ldconfig -p 2>/dev/null | awk -v so="$needed" '$1 == so { print $NF; exit }')"
    [ -n "$found" ] && bundle_one "$found"
  fi
done

for lib in libva libva-drm libva-x11 libva-wayland; do
  install -m0755 "$LIBVA_BUILD/build/va/$lib.so.2" "$LIBDIR/$lib.so.2"
done

# Safety: ensure we never ship toolchain libs that might conflict with system drivers
rm -f "$LIBDIR"/libstdc++.so.* "$LIBDIR"/libgcc_s.so.* "$LIBDIR"/libc.so.* "$LIBDIR"/libm.so.* \
      "$LIBDIR"/libpthread.so.* "$LIBDIR"/librt.so.* "$LIBDIR"/libdl.so.* || true

# Safety: never ship the host GPU driver stack. These libraries must stay in
# lockstep with Unraid's Mesa/GLVND/DRM stack across OS updates.
rm -f "$LIBDIR"/libdrm*.so* "$LIBDIR"/libgbm.so* "$LIBDIR"/libEGL*.so* \
      "$LIBDIR"/libGLESv2.so* "$LIBDIR"/libGL*.so* "$LIBDIR"/libOpenGL.so* \
      "$LIBDIR"/libgallium*.so* "$LIBDIR"/libX11*.so* "$LIBDIR"/libXau.so* \
      "$LIBDIR"/libXdmcp.so* "$LIBDIR"/libXext.so* "$LIBDIR"/libxcb*.so* \
      "$LIBDIR"/libwayland*.so* "$LIBDIR"/libxshmfence.so* "$LIBDIR"/libpciaccess.so* \
      "$LIBDIR"/libLLVM*.so* "$LIBDIR"/libSPIRV*.so* "$LIBDIR"/libsensors.so* \
      "$LIBDIR"/libelf.so* "$LIBDIR"/libedit.so* "$LIBDIR"/libexpat.so* \
      "$LIBDIR"/libz.so* "$LIBDIR"/libzstd.so* "$LIBDIR"/liblzma.so* \
      "$LIBDIR"/libbz2.so* "$LIBDIR"/libffi.so* "$LIBDIR"/libncursesw.so* \
      "$LIBDIR"/libtinfo.so* || true

# Create a wrapper to ensure our lib dir is used for dlopen() as well
cat >"$PKGROOT/usr/local/bin/kms_mosaic" <<'WRAP'
#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
LIBDIR="$SCRIPT_DIR/../lib/kms_mosaic"
export KMS_MOSAIC_REEXEC="$SCRIPT_DIR/kms_mosaic"
export MALLOC_ARENA_MAX="${MALLOC_ARENA_MAX:-4}"
rm -f "$LIBDIR"/libdrm*.so* "$LIBDIR"/libgbm.so* "$LIBDIR"/libEGL*.so* \
      "$LIBDIR"/libGLESv2.so* "$LIBDIR"/libGL*.so* "$LIBDIR"/libOpenGL.so* \
      "$LIBDIR"/libgallium*.so* "$LIBDIR"/libX11*.so* "$LIBDIR"/libXau.so* \
      "$LIBDIR"/libXdmcp.so* "$LIBDIR"/libXext.so* "$LIBDIR"/libxcb*.so* \
      "$LIBDIR"/libwayland*.so* "$LIBDIR"/libxshmfence.so* "$LIBDIR"/libpciaccess.so* \
      "$LIBDIR"/libLLVM*.so* "$LIBDIR"/libSPIRV*.so* "$LIBDIR"/libsensors.so* \
      "$LIBDIR"/libelf.so* "$LIBDIR"/libedit.so* "$LIBDIR"/libexpat.so* \
      "$LIBDIR"/libz.so* "$LIBDIR"/libzstd.so* "$LIBDIR"/liblzma.so* \
      "$LIBDIR"/libbz2.so* "$LIBDIR"/libffi.so* "$LIBDIR"/libncursesw.so* \
      "$LIBDIR"/libtinfo.so* 2>/dev/null || true
export LD_LIBRARY_PATH="$LIBDIR${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$SCRIPT_DIR/kms_mosaic.bin" "$@"
WRAP
chmod +x "$PKGROOT/usr/local/bin/kms_mosaic"

cat >"$PKGROOT/install/slack-desc" <<SLK
|-----handy-ruler------------------------------------------------------|
kms_mosaic: kms_mosaic - KMS compositor with tiled video + terminal panes
kms_mosaic:
kms_mosaic: Single-binary compositor for TTY using DRM/GBM/EGL.
kms_mosaic: Embeds libmpv for video and libvterm for terminals.
kms_mosaic: Portrait and landscape tiling managed through the plugin config page.
kms_mosaic:
kms_mosaic: Homepage: n/a
kms_mosaic:
kms_mosaic:
kms_mosaic:
SLK

# Create Slackware-style .txz without makepkg
VER=$(tr -d '[:space:]' < /work/VERSION)
# Detect binary arch from 'file' output for accurate packaging
case "$BIN_INFO" in
  *x86-64*) PKGARCH=x86_64 ;;
  *aarch64*) PKGARCH=aarch64 ;;
  *ARM*) PKGARCH=arm ;;
  *ppc64le*) PKGARCH=ppc64le ;;
  *) PKGARCH=$(uname -m) ;;
esac
PKGFILE="/work/dist/kms_mosaic-${VER}-${PKGARCH}-1.txz"
tar -C "$PKGROOT" -cJf "$PKGFILE" .
echo "Package created: $PKGFILE"
EOS
chmod +x "$ROOT_DIR/scripts/_container_build.sh"

echo "Launching container $BASE_IMAGE (platform: $DOCKER_PLATFORM) to build Linux binary and .txz..."
docker run --rm --platform="$DOCKER_PLATFORM" -e STRIP_BIN="${STRIP_BIN:-0}" -v "$ROOT_DIR":/work "$BASE_IMAGE" /work/scripts/_container_build.sh
echo "Done. See dist/ for the package."
