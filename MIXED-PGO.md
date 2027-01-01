# Mixed native PGO

This repository supports two selectable `profile-build` workloads:

```sh
# Broad native workload (production macOS/Windows wrappers use this by default)
make -C src profile-build PROFILE_WORKLOAD=mixed

# Stock built-in bench control
make -C src profile-build PROFILE_WORKLOAD=bench
```

Plain `make -C src profile-build` still runs `bench` without Python. Non-PGO
`build` is unchanged. Invalid `profile-build` selections fail during Makefile
parsing. Mixed training requires Python 3.8+ (standard library only) and a
single architecture. Universal builds retain their stock profile path.

## What mixed training covers

`scripts/mixed_pgo.py` starts one instrumented engine and fails on timeout,
engine EOF, UCI errors, rejected commands, profiling diagnostics, or a non-zero
exit. The fixed sequence includes:

- the full built-in `bench` suite (16 MiB, one thread, depth 13);
- depth 12 from startpos, 250k/150k nodes in middlegame/endgame, and a
  four-thread 250k-node search;
- MultiPV 3 at depth 10 after an opening sequence;
- SkyRule history-dependent chase positions, with `searchmoves` and safe/risky
  alternatives rather than FEN-only probes;
- deterministic time-management inputs (`wtime`/`btime`, increments and
  `nodestime`), fixed `movetime`, and fixed nodes;
- ordinary `go ponder movetime 100` followed by `ponderhit`;
- `WB_DualPonderV1` primary hit, secondary hit and cancellation (IDs 1–3);
- `WB_AtomicMissV1` single hit via `ponderhit` (ID 4), then `wbmiss` after
  `wbsingle` (ID 5) and `wbponder` (ID 6).

The clock and `movetime 150` searches use `nodestime=1000`. The driver resets
it to zero before ordinary ponder. All ponders use four threads and wait for
depth 6, without sleeps. Workbench IDs increase across modes and `ucinewgame`.
Dual ponder requires the 3+1 split and, on branch 2, the selection marker.
Each miss replaces the prediction with `h2e2` and requires the matching `ready`
marker and fresh depth-6 progress before `bestmove`.
Thread scheduling can still change node counts, PVs and profile bytes.

Normal `quit` and a successful process exit are required to flush the profile.
Mixed Clang and GCC/MinGW instrumentation uses `-fprofile-update=atomic` for
concurrent counters. Clang merges raw profiles with `llvm-profdata`; GCC checks
for nonempty `.gcda` data in `profdir` before profile use. Training failures
stop the build; there is no fallback to bench.

## Native release paths

`scripts/build-m4.sh` and `scripts/build-windows.sh` default their PGO release
workload to `mixed` and pass it through to `make`. Select the stock control with:

```sh
# macOS arm64
bash scripts/build-m4.sh out-mixed
PROFILE_WORKLOAD=bench bash scripts/build-m4.sh out-bench

# Native Windows Git Bash + MinGW-w64
MAKE=mingw32-make bash scripts/build-windows.sh out-mixed
PROFILE_WORKLOAD=bench MAKE=mingw32-make bash scripts/build-windows.sh out-bench
```

The Windows wrapper resolves Python before narrowing `PATH`; set `PYTHON` to a
Python 3 executable when the default is not available. Both wrappers retain
strict shell error handling, and the Windows release keeps
`-Werror=missing-profile`. Windows `PGO=no` skips training entirely.

The release workflow exposes `profile_workload` on manual dispatch, defaulting
to `mixed`, with `bench` available for comparison. The lightweight
`tests/test_mixed_pgo.py` test uses a fake UCI peer: it verifies the deterministic
transcript and checks failures for unsupported options, EOF, rejected commands,
stale IDs, premature `bestmove`, missing search progress, timeout, wrong SkyRule
move, profiling diagnostics and non-zero exit. It does not compile or run an engine.

## Diagnostics and comparison

Run the lightweight tests or smoke-test an engine supporting both V1 options
from the directory containing the binary and its NNUE:

```sh
python3 tests/test_mixed_pgo.py
(cd out-mixed && python3 ../scripts/mixed_pgo.py ./pikafish)
```

Only instrumented binaries generate profile data. The driver must exit zero
and print `Mixed PGO training complete`. For A/B comparisons use separate
output directories, the same revision, NNUE and compiler, and identical
verification and speed tests on the final binaries. The release verification
bench is independent of the training choice.
