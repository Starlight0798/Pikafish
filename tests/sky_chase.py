#!/usr/bin/env python3
"""UCI regressions for the SkyRule match guard. Pass the engine path as argv[1]."""

from pathlib import Path
import subprocess
import sys


# Initial FEN, six chases with replies, risky continuations, safe alternative.
# Includes a rook chasing two targets, a knight loop, two non-repetitions,
# and a line where the opponent also sometimes chases.
CASES = [
    ("2bak4/1c1ra4/2n1b4/pRPNp2Np/9/4Pn3/P3cC2P/6r2/7R1/2BAKAB2 b - - 6 20",
     "g2g3 h1f1 g3g6 f1h1 g6g3 h1f1 g3g6 f1h1 g6g3 h1f1 g3g6 f1h1",
     "g6g3 f4h3 f4h5 c7a8", "b8c8"),
    ("4k4/9/2N1b4/9/4n1b2/4C4/5n3/4B4/4A4/5K3 b - - 46 89",
     "f3g1 e2g0 g1f3 g0e2 f3g1 e2g0 g1f3 g0e2 f3g1 e2g0 g1f3 g0e2",
     "f3g1 f3d2 f3d4", "g5i7"),
    ("4kab2/4a4/2P1b4/7r1/4C1c2/8R/9/4B4/9/2BAKA3 b - - 22 44",
     "h6e6 e5a5 e6c6 c7b7 c6b6 b7c7 b6a6 a5d5 a6d6 d5f5 d6f6 f5d5",
     "f6c6 f6f5 f6d6 g5g7", "g5e5"),  # check
    ("3ak4/4a4/b4c2b/p4C3/1n7/4R1P2/7p1/4B1r2/4A4/3NKAB2 w - - 0 40",
     "f6g6 h3g3 e4b4 b5d6 b4d4 d6c8 d4c4 c8d6 c4c6 d6e4 g6g7 a7c9",
     "c6c4 c6e6", "c6c9"),  # capture
    ("2ba5/4ak3/4b4/N7P/4Nc2n/9/P8/4B4/4A4/3AK4 b - - 0 37",
     "i5g6 e5f3 f5f6 f3e5 f6f5 e5c4 f5f6 c4e5 f6f5 e5f3 f5f6 f3e5",
     "f6f5 f6e6 g6f4 g6h4 g6h8", "g6i5"),
]


def run(engine):
    with subprocess.Popen([str(engine)], cwd=engine.parent, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as proc:
        def send(cmd):
            print(cmd, file=proc.stdin, flush=True)

        def wait_for(prefix):
            for line in proc.stdout:
                if line.startswith(prefix):
                    return line.strip()
            raise RuntimeError(f"Engine exited before {prefix}")

        def best(fen, history, choices="", limit="depth 2"):
            send("position fen " + fen + (" moves " + history if history else ""))
            send("go " + limit + (" searchmoves " + choices if choices else ""))
            return wait_for("bestmove ").split()[1]

        try:
            send("uci")
            wait_for("uciok")
            send("setoption name Threads value 1")
            send("isready")
            wait_for("readyok")
            for fen, history, risky, safe in CASES:
                prefix, sixth, _ = history.rsplit(" ", 2)
                assert best(fen, prefix, sixth) == sixth, history
                assert best(fen, history, risky) == "(none)", history
                assert best(fen, history, risky + " " + safe) == safe, history
                assert best(fen, history) not in risky.split() + ["(none)"], history

            # Identical boards, but only the full uninterrupted streak is limited.
            fen, history, _, _ = CASES[1]
            assert best(fen, "", "f3g1") == "f3g1"
            idle = history.replace("f3g1 e2g0 g1f3", "f3h4 e2g0 h4f3", 1)
            assert best(fen, idle, "f3g1") == "f3g1"
            assert best(fen, history, "f3g1") == "(none)"
            # Two evasions also chase the cannon. Neither adds to the count,
            # and the second (the only legal response) must not be excluded.
            fen = "4ka3/4a3C/4R4/4p2r1/2p6/P4n3/2P6/9/4A4/4KA3 b - - 2 29"
            prefix = "h6i6 i8h8 i6h6 h8i8 h6h8 i8i9 h8h9 i9i8 h9i9 i8g8 i9g9 g8i8"
            assert best(fen, prefix, "g9g8") == "g9g8"
            assert best(fen, prefix + " g9g8 i8i9") == "g8g9"
            assert best(fen, prefix + " g9g8 i8i9 g8g9 i9i8", "g9g8") == "(none)"

            # A long check/idle cycle must not be treated as continuous chasing.
            fen = "4ka3/4a4/8b/9/3R5/6B1r/9/9/9/2BAKA3 w - - 4 80"
            assert best(fen, ("d5c5 e9d9 c5d5 d9e9 " * 8).strip(), "d5c5") == "d5c5"

            send("setoption name Threads value 4")
            send("isready")
            wait_for("readyok")
            for fen, history, risky, _ in CASES:
                assert best(fen, history, limit="nodes 1") not in risky.split() + ["(none)"], history
        finally:
            if proc.poll() is None:
                send("quit")
        assert proc.wait(timeout=10) == 0
    print("SkyRule chase guard: OK")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
