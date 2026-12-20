#!/usr/bin/env bash
# Build the upstream RPM specs on the same Fedora base as the final image.
set -euo pipefail

: "${TESSEL_REF:?TESSEL_REF must identify the upstream packaging commit}"
work=/var/tmp/tessel-build
mkdir -p "$work" /out
git init "$work/source"
git -C "$work/source" remote add origin https://github.com/GloriousEggroll/tessel-desktop.git
git -C "$work/source" fetch --depth=1 origin "$TESSEL_REF"
git -C "$work/source" checkout --detach FETCH_HEAD

# Anatase's bootc image does not expose a conventional root home.
export HOME="$work/home"
topdir="$work/rpmbuild"
mkdir -p "$HOME" "$topdir"/{BUILD,BUILDROOT,RPMS,SOURCES,SPECS,SRPMS}
printf '%%_topdir %s\n' "$topdir" > "$HOME/.rpmmacros"
mapfile -t specs < <(find "$work/source/distribution/fedora" -mindepth 2 -maxdepth 2 -name '*.spec' | sort)
if (( ${#specs[@]} < 30 )); then
    echo "Unexpectedly few Tessel specs" >&2
    exit 1
fi

# Nobara's shell spec makes video wallpaper tools mandatory. Fedora's
# ffmpeg-free already provides ffprobe and its corresponding libraries.
# mpvpaper is optional at runtime (the settings UI detects its absence).
shell_spec="$work/source/distribution/fedora/tessel-shell/tessel-shell.spec"
sed -i -E \
    -e 's/^Requires:[[:space:]]+mpvpaper[[:space:]]*$/Recommends:     mpvpaper/' \
    -e 's/^Requires:[[:space:]]+ffmpeg-libs[[:space:]]*$/Requires:       (ffmpeg-libs or ffmpeg-free)/' \
    "$shell_spec"

# Nobara's wallpaper package is distribution-specific. Upstream explicitly
# supports falling back to the bundled Slate wallpaper on other distributions.
# Folder recoloring is optional when papirus-folders is not available.
meta_spec="$work/source/distribution/fedora/tessel-meta/tessel-meta.spec"
sed -i -E \
    -e 's/^Requires:[[:space:]]+nobara-community-wallpapers[[:space:]]*$/Recommends:     nobara-community-wallpapers/' \
    -e 's/^Requires:[[:space:]]+papirus-folders[[:space:]]*$/Recommends:     papirus-folders/' \
    "$meta_spec"

# PDF4QT is a Nobara dependency; allow Fedora's native PDF viewer instead.
sed -i -E 's/^Requires:[[:space:]]+pdf4qt[[:space:]]*$/Requires:       (pdf4qt or papers)/' "$meta_spec"

# Resolve build dependencies using Anatase/Fedora repos only.
dnf -y builddep "${specs[@]}"

# Headless CI has no NVIDIA GPU. Xwayland's GLVND auto-selection crashed in
# libnvidia-egl-gbm during the upstream window-icon test. Test scripts clear
# their environment, but explicitly forward WLR_XWAYLAND. Pin Mesa only in
# the test subprocess; the installed compositor and drivers are unchanged.
wc_spec="$work/source/distribution/fedora/tessel-wc/tessel-wc.spec"
test -x /usr/bin/Xwayland
test -r /usr/share/glvnd/egl_vendor.d/50_mesa.json
cat > "$work/headless-xwayland" <<'XWAYLAND_TEST'
#!/bin/sh
export __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json
export LIBGL_ALWAYS_SOFTWARE=1
exec /usr/bin/Xwayland "$@"
XWAYLAND_TEST
chmod 0755 "$work/headless-xwayland"
grep -Fxq '%meson_test' "$wc_spec"
sed -i '/^%meson_test$/i export WLR_XWAYLAND=/var/tmp/tessel-build/headless-xwayland' "$wc_spec"

# BEGIN anatase-libinput-compat
# libinput 1.33 added a camera lens-cover switch. Wlroots does not expose
# this type; its existing bool conversion already ignores unknown events.
# Scope the patch to the known source snapshot; do not disable warnings.
if grep -Fqx '%{!?commit:%global commit 7ecba050246f1b003aa2cfaf1f27ddbbfabeb5e3}' "$wc_spec"; then
    grep -q '^%autosetup -n ' "$wc_spec"
    sed -i "/^%autosetup -n /a sed -i 's/switch (type) {/switch (type) { default: return false;/' components/wc/subprojects/wlroots/backend/libinput/switch.c" "$wc_spec"
fi
# END anatase-libinput-compat
# Upstream's vendor release assets may not be published. Recreate missing
# archives from the exact spec-pinned source and Cargo.lock, as upstream does.
export CARGO_HOME="$work/vendor-cargo-home"
mkdir -p "$CARGO_HOME"
ensure_sources() {
    local spec="$1" source_url vendor_url archive vendor lock actual tmp
    spectool -g -C "$topdir/SOURCES" "$spec"
    source_url=$(rpmspec -P "$spec" | sed -n 's/^Source0:[[:space:]]*//p')
    vendor_url=$(rpmspec -P "$spec" | sed -n 's/^Source1:[[:space:]]*//p')
    case "$vendor_url" in
        */releases/download/vendor-*/tessel-desktop-vendor-*.tar.xz)
            vendor="$topdir/SOURCES/${vendor_url##*/}"
            if [[ ! -s "$vendor" ]]; then
                archive="$topdir/SOURCES/${source_url##*/}"
                test -s "$archive"
                lock=${vendor##*-}
                lock=${lock%.tar.xz}
                tmp=$(mktemp -d "$work/vendor.XXXXXX")
                mkdir "$tmp/src"
                tar -xzf "$archive" -C "$tmp/src" --strip-components=1
                actual=$(sha256sum "$tmp/src/Cargo.lock" | cut -c1-12)
                if [[ "$actual" != "$lock" ]]; then
                    echo "Cargo.lock hash mismatch: $actual != $lock" >&2
                    return 1
                fi
                echo "Generating missing vendor archive for lock $lock"
                (cd "$tmp/src" && cargo vendor --locked --versioned-dirs "$tmp/vendor")
                find "$tmp/vendor" -path '*/windows*' \( -name '*.a' -o -name '*.lib' \) -delete
                tar -C "$tmp" -cJf "$vendor.tmp" vendor
                mv "$vendor.tmp" "$vendor"
                rm -rf "$tmp"
            fi
            ;;
    esac
}

# Download each spec's pinned sources. Never install Nobara RPMs.
# Cache individual spec output only within an identical base, installed build
# dependency set and local build implementation. Specs with additional source
# files are keyed by their complete packaging directory.
cache=/component-cache
mkdir -p "$cache"
envkey=$( { rpm -qa --qf '%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}\n' | sort; sha256sum /usr/local/bin/build-tessel.sh; printf '%s\n' "${BASE_CACHE_KEY:?}"; } | sha256sum | cut -d' ' -f1)
# BEGIN anatase-libinput-compat
# Reuse build #49's cache only if removing these narrowly scoped additions
# reproduces its exact builder script. Base and RPM dependency fingerprints
# remain part of the key; tessel-wc always uses the new fingerprint.
current_envkey=$envkey
legacy_envkey=
legacy_builder_sha=28c47492eb57d7b2967614055a1c64c168dbb2cba0fe289714eed3e80854c466
if [[ $(sed '/^# BEGIN anatase-libinput-compat$/,/^# END anatase-libinput-compat$/d' /usr/local/bin/build-tessel.sh | sha256sum | cut -d' ' -f1) == "$legacy_builder_sha" ]]; then
    legacy_envkey=$( { rpm -qa --qf '%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}\n' | sort; printf '%s  /usr/local/bin/build-tessel.sh\n' "$legacy_builder_sha"; printf '%s\n' "${BASE_CACHE_KEY:?}"; } | sha256sum | cut -d' ' -f1)
fi
# END anatase-libinput-compat
for spec in "${specs[@]}"; do
# BEGIN anatase-libinput-compat
    envkey=$current_envkey
    if [[ -n $legacy_envkey && $spec != "$wc_spec" ]]; then
        envkey=$legacy_envkey
    fi
# END anatase-libinput-compat
    key=$( { printf '%s\n' "$envkey"; (cd "$(dirname "$spec")"; find . -type f -print0 | sort -z | xargs -0 sha256sum); } | sha256sum | cut -d' ' -f1)
    slot="$cache/$key"
    if [[ -s "$slot/SHA256SUMS" ]] && (cd "$slot"; sha256sum --strict -c SHA256SUMS && test "$(find . -maxdepth 1 -name '*.rpm' | wc -l)" -eq "$(wc -l < SHA256SUMS)"); then
        echo "=== Cached $spec ==="
        cp "$slot/"*.rpm /out/
        continue
    fi
    echo "=== Building $spec ==="
    ensure_sources "$spec"
    find "$topdir/RPMS" -name '*.rpm' -delete
    rpmbuild -bb --define "_topdir $topdir" --define "tessel_cargo_target_dir $work/target" "$spec"
    tmp=$(mktemp -d "$cache/.tmp.XXXXXX")
    find "$topdir/RPMS" -name '*.rpm' -exec cp -t "$tmp" {} +
    (cd "$tmp"; sha256sum -- *.rpm > SHA256SUMS)
    rm -rf "$slot"
    mv "$tmp" "$slot"
    cp "$slot/"*.rpm /out/
done
test -n "$(find /out -name 'tessel-meta-*.rpm' -print -quit)"
