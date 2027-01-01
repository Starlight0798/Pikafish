#!/usr/bin/env bash
# Native Git Bash + MinGW-w64. Build in isolation, never reuse profile data.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(uname -s) == MINGW* || $(uname -s) == MSYS* ]] || { echo 'Native Windows required' >&2; exit 1; }
source scripts/native-build.sh
arch=${ARCH:-x86-64-avx2}
pgo=${PGO:-yes}
lto=${LTO:-yes}
case "$arch" in x86-64-avx2|x86-64-bmi2) ;; *) echo 'Invalid ARCH' >&2; exit 2;; esac
for opt in "$pgo" "$lto"; do
    [[ $opt == yes || $opt == no ]] || { echo 'Set PGO and LTO to yes or no' >&2; exit 2; }
done
prepare_build "${1:-src/pikafish-win-$arch}" src/pikafish.nnue "$pgo"
# Resolve Python before reducing PATH; native make needs a Windows path.
if [[ $pgo == yes && $profile_workload == mixed ]]; then
    python_bin=$(command -v "${PYTHON:-python}") || { echo 'Mixed PGO requires Python 3 (set PYTHON)' >&2; exit 1; }
    PYTHON=$(cygpath -am "$python_bin")
    export PYTHON
fi
# Keep native GNU make away from long/conflicting PATHs and Windows find.exe.
make_bin=$(command -v "${MAKE:-make}")
gcc_bin=$(dirname "$(command -v g++)")
export PATH="/usr/bin:$gcc_bin:$(dirname "$make_bin"):$(cygpath -S):$(cygpath -W)"
[[ $(g++ -dumpmachine) == x86_64-w64-mingw32 ]] || { echo 'Expected x64 MinGW-w64 GCC' >&2; exit 1; }
g++ --version > "$build/compiler.txt"
target=build
if [[ $pgo == yes ]]; then target=profile-build; fi
shell=sh
if "$make_bin" --version | grep -qi mingw; then
    shell=$(cygpath -ms /usr/bin/sh.exe)
    make_bin=$(cygpath -u "$(cygpath -ms "${make_bin%.exe}.exe")")
fi
"$make_bin" -j"${JOBS:-4}" "$target" ARCH="$arch" COMP=mingw CXX=g++ SHELL="$shell" \
    MINGW_LTO="$lto" GIT_SHA="$sha" GIT_DATE="$stamp" GIT_DIFFINDEX= \
    PROFILE_WORKLOAD="$profile_workload" EXTRAPROFILEFLAGS=-Werror=missing-profile
printf '%s\n' "Native Windows $arch GCC PGO=$pgo LTO=$lto" > "$build/build.txt"
mv pikafish.exe pikafish.nnue "$build/compiler.txt" "$build/build.txt" "$out/"
echo "Built $out/pikafish.exe ($arch, PGO=$pgo LTO=$lto)"
