#!/usr/bin/env bash
set -euo pipefail
if (( UID != 0 )); then
    exec sudo -- "$0" "$@"
fi
cd "$(dirname "$0")"
image="localhost/my-anatase:latest"
base=i.anatase.org/base:stable
digest=$(skopeo inspect --no-tags --format '{{.Digest}}' "docker://$base")
bash prepare-rpms.sh "${base%:stable}@$digest"
podman build --network=host --pull=always --file Containerfile --build-arg "BASE_IMAGE=${base%:stable}@$digest" --tag "$image" .
bootc switch --transport containers-storage "$image"
bootc update
