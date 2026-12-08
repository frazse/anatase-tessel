#!/usr/bin/env bash
# Build the pinned RPMs and extract only the packages into the build context.
set -euo pipefail
cd "$(dirname "$0")"
base=${1:?Pass a digest-pinned Anatase base image}
[[ $base =~ @sha256:[0-9a-f]{64}$ ]]
image=localhost/anatase-tessel-rpm-builder:cache
tmp=$(mktemp -d .tessel-rpms.tmp.XXXXXX)
cleanup() {
    rm -rf "$tmp"
    podman image rm "$image" >/dev/null 2>&1 || true
}
trap cleanup EXIT
podman build --pull=always --file Containerfile.rpms --build-arg "BASE_IMAGE=$base" --tag "$image" .
podman run --rm --entrypoint /bin/bash "$image" -c 'tar -C /out -cf - .' | tar --no-same-owner -xf - -C "$tmp"
(cd "$tmp"; test -n "$(find . -name 'tessel-meta-*.rpm' -print -quit)"; sha256sum -- *.rpm > SHA256SUMS)
rm -rf .tessel-rpms
mv "$tmp" .tessel-rpms
