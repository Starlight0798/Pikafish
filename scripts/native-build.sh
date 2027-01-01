#!/usr/bin/env bash
# Shared by the two native builds. Run from the repository or an extracted source release.
prepare_build() {
    profile_workload=${PROFILE_WORKLOAD-mixed}
    if [[ ${3:-yes} == yes ]]; then
        case "$profile_workload" in
            bench|mixed) ;;
            *) echo 'PROFILE_WORKLOAD must be bench or mixed' >&2; exit 2;;
        esac
    fi
    mkdir -p "$1"
    out=$(cd "$1" && pwd)
    build=$(mktemp -d "$out/.build.XXXXXX")
    trap 'rm -rf "$build"' EXIT
    if [[ -e .git ]]; then
        # Take current tracked sources, not old objects, networks or profiles.
        git ls-files -z -- src scripts | tar -cf - --null -T - | tar -xf - -C "$build"
        # Stage the current training script even in an uncommitted checkout.
        if [[ ${3:-yes} == yes && $profile_workload == mixed ]]; then
            cp scripts/mixed_pgo.py "$build/scripts/"
        fi
        sha=$(git rev-parse HEAD | cut -c1-8)
        stamp=$(git show -s --format=%cs HEAD | tr -d -)
    else
        mkdir "$build/src"
        cp -R scripts "$build/"
        cp -R src/{*.cpp,*.h,Makefile,external,nnue,universal} "$build/src/"
        sha=${GIT_SHA:?Set GIT_SHA in an exported source tree}
        stamp=${GIT_DATE:?Set GIT_DATE in an exported source tree}
    fi
    local net=${NNUE_FILE:-$2}
    if [[ -f "$net" ]]; then
        cp "$net" "$build/src/pikafish.nnue"
    elif [[ -n ${NNUE_FILE:-} ]]; then
        echo "Missing NNUE_FILE: $net" >&2; exit 1
    else
        curl --fail --location --max-time 300 -o "$build/src/pikafish.nnue" \
            https://github.com/official-pikafish/Networks/releases/download/master-net/pikafish.nnue
    fi
    cd "$build/src"
    local expected=071aefc0730e124876a97609a4a75624d62fa5d3155858c9646a1a8272e9e458
    if [[ $(uname -s) == Darwin ]]; then
        printf '%s  pikafish.nnue\n' "$expected" | shasum -a 256 -c -
    else
        printf '%s  pikafish.nnue\n' "$expected" | sha256sum -c -
    fi
}
