#!/usr/bin/env bash
# One-shot desktop test; no persistent Flatpak overrides.
set -euo pipefail
cd "$(dirname "$0")"
case "${XDG_CURRENT_DESKTOP:-}" in
    *Tessel*|*tessel*) ;;
    *) echo "Run this from a terminal in the Tessel desktop, not Game Mode or SSH." >&2; exit 1 ;;
esac
bits=${1:-}
if [[ -z "$bits" ]]; then
    pid=$(pgrep -u "$(id -u)" -x steam | head -n1 || true)
    if [[ -z "$pid" ]]; then
        echo "Start normal Steam first, or pass 64 or 32 explicitly." >&2
        exit 1
    fi
    case "$(od -An -tu1 -j4 -N1 "/proc/$pid/exe" | tr -d '[:space:]')" in
        1) bits=32 ;;
        2) bits=64 ;;
        *) echo "Cannot identify Steam executable architecture." >&2; exit 1 ;;
    esac
fi
case "$bits" in 32|64) ;; *) echo "Usage: bash test-steam.sh [32|64]" >&2; exit 1;; esac
lib="$(pwd -P)/libextest-$bits.so"
test -s "$lib"
sha256sum -c SHA256SUMS
flatpak run --command=sh org.anatase.Steam -c 'test -r "$1" && test -w /dev/uinput' sh "$lib" ||
    { echo "Library or uinput is not accessible inside Steam; aborting." >&2; exit 1; }
echo "Testing $bits-bit Steam with $lib"
echo "Close any running games before continuing."
read -r -p "Restart Steam for this one-off test? [y/N] " answer
[[ "$answer" == y || "$answer" == Y ]] || exit 0
flatpak kill org.anatase.Steam 2>/dev/null || true
exec flatpak run --env=LD_PRELOAD="$lib" org.anatase.Steam
