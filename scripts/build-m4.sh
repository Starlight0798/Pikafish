#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")/.."
output=src/pikafish-m4-sky
network=pikafish.nnue
sha256=071aefc0730e124876a97609a4a75624d62fa5d3155858c9646a1a8272e9e458

# Isolate the PGO run from other builds and their working-directory networks.
mkdir -p "$output"
build=$(mktemp -d "$output/.build.XXXXXX")
trap 'rm -rf "$build"' EXIT
git ls-files -z -- src scripts | tar -cf - --null -T - | tar -xf - -C "$build"

if [[ -f "$output/$network" ]]; then
    cp "$output/$network" "$build/src/$network"
else
    curl -fL --max-time 300 -o "$build/src/$network" \
        "https://github.com/official-pikafish/Networks/releases/download/master-net/$network"
fi
printf '%s  %s\n' "$sha256" "$build/src/$network" | shasum -a 256 -c -

make -C "$build/src" -j4 profile-build ARCH=apple-silicon COMP=clang CPPFLAGS=-DPIKAFISH_M4
mv "$build/src/$network" "$output/"
mv "$build/src/pikafish" "$output/"
