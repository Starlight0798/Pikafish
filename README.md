<div align="center">

  [![Pikafish][pikafish-logo]][website-link]


  <h3>Pikafish</h3>

  A free and strong UCI xiangqi engine.
  <br>
  <strong>[Explore Pikafish docs »][wiki-link]</strong>
  <br>
  <br>
  [Report bug][issue-link]
  ·
  [Open a discussion][discussions-link]
  ·
  [Discord][discord-link]
  ·
  [Blog][website-blog-link]

  [![Build][build-badge]][build-link]
  [![License][license-badge]][license-link]
  <br>
  [![Release][release-badge]][release-link]
  [![Commits][commits-badge]][commits-link]
  <br>
  [![Website][website-badge]][website-link]
  [![Fishtest][fishtest-badge]][fishtest-link]
  [![Discord][discord-badge]][discord-link]

</div>

## Overview

[Pikafish][website-link] is a **free and strong UCI xiangqi engine** derived from
[Stockfish][stockfish-link] that analyzes xiangqi positions and computes the optimal moves.

Pikafish **does not include a graphical user interface** (GUI) that is required
to display a chessboard and to make it easy to input moves. These GUIs are
developed independently from Pikafish and are available online. **Read the
documentation for your GUI** of choice for information about how to use
Pikafish with it.

See also the Pikafish [documentation][wiki-usage-link] for further usage help.

## Files

This distribution of Pikafish consists of the following files:

  * [README.md][readme-link], the file you are currently reading.

  * [Copying.txt][license-link], a text file containing the GNU General Public
    License version 3.

  * [AUTHORS][authors-link], a text file with the list of authors for the official Pikafish project.

  * [src][src-link], a subdirectory containing the full source code, including a
    Makefile that can be used to compile Pikafish on Unix-like systems.

  * a file with the .nnue extension, storing the neural network for the NNUE
    evaluation.

## Contributing

__See [Contributing Guide](./CONTRIBUTING.md).__

### Donating hardware

Improving Pikafish requires a massive amount of testing. You can donate your
hardware resources by installing the [Fishtest Worker][worker-link] and viewing
the current tests on [Fishtest][fishtest-link].

### Improving the code

In the [chessprogramming wiki][programming-link], many techniques used in
Pikafish are explained with a lot of background information.
The [section on Stockfish][programmingsf-link] describes many features
and techniques used by Stockfish. However, it is generic rather than
focused on Stockfish's precise implementation.

The engine testing is done on [Fishtest][fishtest-link].
If you want to help improve Pikafish, please read this [guideline][guideline-link]
first, where the basics of Pikafish development are explained.

Discussions about Pikafish take place these days mainly in the Pikafish
[Discord server][discord-link]. This is also the best place to ask questions
about the codebase and how to improve it.


## Compiling Pikafish

Pikafish has support for 32 or 64-bit CPUs, certain hardware instructions,
big-endian machines such as Power PC, and other platforms.

On Unix-like systems, it should be easy to compile Pikafish directly from the
source code with the included Makefile in the folder `src`. In general, it is
recommended to run `make help` to see a list of make targets with corresponding
descriptions.

```
cd src
make -j profile-build
```

Detailed compilation instructions for all platforms can be found in our
[documentation][wiki-compile-link]. Our wiki also has information about
the [UCI commands][wiki-uci-link] supported by Pikafish.

### SkyRule repetition handling

All builds require `Repetition Rule = SkyRule` (the only UCI combo choice).
Supply `position startpos moves ...` or `position fen <initial FEN> moves ...`;
a standalone FEN cannot recover earlier moves. A first repeated board is not
an automatic win or loss.

The 2026-12-25 trial orders check > one-move mate threat > new chase > idle.
A capture resets both streaks. A king evading check with a chase plays an
idle move; another such evasion preserves the streak without incrementing it.
Changing attackers or targets does not reset a chase. A moving attacker
can renew a chase against the same target from a new square; unchanged
attacks by stationary pieces do not count. Pure chases and pure
mate threats are limited to six. A piece checking six times in a row cannot
check again, even as part of a double check. A different piece can take over;
the overall limit is 12 checks by two pieces or 18 by three or more. These
piece-specific limits are inferred from game records and server rejections.
Mutual long threats and threat vs chase draw. Mixed uninterrupted
forcing runs are limited to 12 (one mover) or 18 (more). The December 30–31
rejections suggest that a check/chase run has its own one-mover limit of
12 after a mate threat. Count all movers in that run, not just the last
12 moves. For mixed runs including mate threats, also check the full
uninterrupted sequence. Six pure threats,
counting actual movers for mixed runs and extending 18 to three or more are
local assumptions, not published server parameters. The trial is not
necessarily active in every room. Fivefold repetition counts the base board
and quiet returns (both latest moves idle); it does not interrupt a forcing
sequence. After 18 forcing moves, switching attack type cannot extend the run.

If another legal move exists, the engine excludes continuations at the cap,
except captures and immediate wins. This also applies to `searchmoves`:
if the request contains only excluded moves, the engine returns `bestmove (none)`.
Run `python3 tests/sky_chase.py src/pikafish-m4-sky/pikafish` to test it.

### Native SkyRule releases

See [SKYRULE-RELEASE.md](SKYRULE-RELEASE.md) for pinned Windows AVX2 and
macOS arm64 PGO builds, native acceptance tests, tagging and workbench import.
On Windows with Git Bash and MinGW-w64 on PATH, run `bash scripts/build-windows.sh`
(set `MAKE=mingw32-make` when using the original MinGW executable name).

### Apple M4 match build

From the root of a Git checkout on Apple Silicon, run `./scripts/build-m4.sh`.
This uses Clang and the existing Apple Silicon profile-guided build, with UCI
defaults of 4 threads and a 256 MiB hash table. A GUI can override both options.
Standard builds default to one thread and a 16 MiB hash table.

The script places `pikafish` and `pikafish.nnue` together in `src/pikafish-m4-sky/`.
It downloads the official network on the first build and checks its SHA-256
before each build. For offline builds, put the matching network in that output
directory first. The build leaves `src/pikafish.nnue` untouched.

## Terms of use

### GNU General Public License version 3

Pikafish is free and distributed under the
[**GNU General Public License version 3**][license-link] (GPL v3). Essentially,
this means you are free to do almost exactly what you want with the program,
including distributing it among your friends, making it available for download
from your website, selling it (either by itself or as part of some bigger
software package), or using it as the starting point for a software project of
your own.

The only real limitation is that whenever you distribute Pikafish in some way,
you MUST always include the license and the full source code (or a pointer to
where the source code can be found) to generate the exact binary you are
distributing. If you make any changes to the source code, these changes must
also be made available under GPL v3.

## Acknowledgements

Pikafish uses neural networks trained on [data provided by the Pika Xiangqi Zero
project][px0-data-link], which is made available under the [Open Database License][odbl-link] (ODbL).

[authors-link]:			https://github.com/official-pikafish/Pikafish/blob/master/AUTHORS
[build-badge]:			https://img.shields.io/github/actions/workflow/status/official-pikafish/Pikafish/pikafish.yml?branch=master&style=for-the-badge&label=pikafish&logo=github
[build-link]:				https://github.com/official-pikafish/Pikafish/actions/workflows/pikafish.yml
[commits-badge]:		https://img.shields.io/github/commits-since/official-pikafish/Pikafish/latest?style=for-the-badge
[commits-link]:			https://github.com/official-pikafish/Pikafish/commits/master
[discord-badge]:			https://img.shields.io/discord/1013130558089478144?style=for-the-badge&label=discord&logo=Discord
[discord-link]:			https://discord.com/invite/uSb3RXb7cY
[discussions-link]:   https://github.com/official-pikafish/Pikafish/discussions/new
[fishtest-badge]:			https://img.shields.io/website?style=for-the-badge&down_color=red&down_message=Offline&label=Fishtest&up_color=success&up_message=Online&url=https://test.pikafish.org
[fishtest-link]:			https://test.pikafish.org
[guideline-link]:			https://github.com/glinscott/fishtest/wiki/Creating-my-first-test
[issue-link]:         https://github.com/official-pikafish/Pikafish/issues/new?assignees=&labels=&template=BUG-REPORT.yml
[license-badge]:			https://img.shields.io/github/license/official-pikafish/Pikafish?style=for-the-badge&label=license&color=success
[license-link]:			https://github.com/official-pikafish/Pikafish/blob/master/Copying.txt
[pikafish-logo]:			https://pikafish.org/assets/logo_256.png
[programming-link]:		https://www.chessprogramming.org/Main_Page
[programmingsf-link]:	https://www.chessprogramming.org/Stockfish
[qqgroup-link]:			https://jq.qq.com/?_wv=1027&k=FORWUh4W
[readme-link]:			https://github.com/official-pikafish/Pikafish/blob/master/README.md
[release-badge]:			https://img.shields.io/github/v/release/official-pikafish/Pikafish?style=for-the-badge&label=official%20release
[release-link]:			https://github.com/official-pikafish/Pikafish/releases/latest
[src-link]:				https://github.com/official-pikafish/Pikafish/tree/master/src
[stockfish-link]:			https://github.com/official-stockfish/Stockfish
[uci-link]:				https://backscattering.de/chess/uci/
[website-badge]:		https://img.shields.io/website?style=for-the-badge&down_color=red&down_message=Offline&label=website&up_color=success&up_message=Online&url=https://pikafish.org
[website-link]:			https://pikafish.org
[website-blog-link]:  https://pikafish.org/
[wiki-link]:          https://github.com/official-pikafish/Pikafish/wiki
[wiki-compile-link]:  https://github.com/official-pikafish/Pikafish/wiki/Compiling-from-source
[wiki-uci-link]:      https://github.com/official-pikafish/Pikafish/wiki/UCI-&-Commands
[wiki-usage-link]:    https://github.com/official-pikafish/Pikafish/wiki/Download-and-usage
[worker-link]:			https://github.com/xyztnecniV/yolo
[px0-data-link]:      https://www.kaggle.com/datasets/pikacat/px0data
[odbl-link]:          https://opendatacommons.org/licenses/odbl/odbl-10.txt