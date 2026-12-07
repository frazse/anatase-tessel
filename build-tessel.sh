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

# Resolve build dependencies using Anatase/Fedora repos only.
dnf -y builddep "${specs[@]}"

# Download each spec's pinned sources and vendor tarball. Never install Nobara RPMs.
for spec in "${specs[@]}"; do
    echo "=== Building $spec ==="
    spectool -g -C "$topdir/SOURCES" "$spec"
    rpmbuild -bb --define "_topdir $topdir" --define "tessel_cargo_target_dir $work/target" "$spec"
done
find "$topdir/RPMS" -name '*.rpm' -exec cp -t /out {} +
test -n "$(find /out -name 'tessel-meta-*.rpm' -print -quit)"
