#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(uname -s) == Darwin && $(uname -m) == arm64 ]] || { echo 'Native macOS arm64 required' >&2; exit 1; }
source scripts/native-build.sh
output=${1:-src/pikafish-m4-sky}
prepare_build "$output" "$output/pikafish.nnue"
export MACOSX_DEPLOYMENT_TARGET=26.0
clang++ --version > "$build/compiler.txt"
make -j"${JOBS:-4}" profile-build ARCH=apple-silicon COMP=clang CPPFLAGS=-DPIKAFISH_M4 \
    PROFILE_WORKLOAD="$profile_workload" GIT_SHA="$sha" GIT_DATE="$stamp" GIT_DIFFINDEX=
printf '%s\n' 'Native macOS apple-silicon Clang PGO=yes LTO=yes -DPIKAFISH_M4' > "$build/build.txt"
mv pikafish pikafish.nnue "$build/compiler.txt" "$build/build.txt" "$out/"
