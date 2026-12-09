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
mkdir -p .tessel-component-cache
# Keep compiler output and cache outside the image layers.
podman run --rm --user 0 --entrypoint /bin/bash \
    -e "TESSEL_REF=${TESSEL_REF_OVERRIDE:-$(sed -n 's/^ARG TESSEL_REF=//p' Containerfile.rpms)}" \
    -e "BASE_CACHE_KEY=$base" \
    -v "$PWD/.tessel-component-cache:/component-cache:Z" \
    -v "$PWD/$tmp:/out:Z" \
    "$image" /usr/local/bin/build-tessel.sh
# Rootful files are not needed; rootless Podman maps container root to the runner.
(cd "$tmp"; test -n "$(find . -name 'tessel-meta-*.rpm' -print -quit)"; sha256sum -- *.rpm > SHA256SUMS)
rm -rf .tessel-rpms
mv "$tmp" .tessel-rpms
