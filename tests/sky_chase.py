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
    # The next capture-free move creates mate in one, not an idle move.
    ("3ak4/3ra4/9/9/5R3/9/9/B8/4K4/6B2 w - - 0 98",
     "f5i5 e9f9 i5f5 f9e9 f5g5 e9f9 g5f5 f9e9 " * 3,
     "f5i5 f5g5 f5h5", "f5f4"),
    # A bishop uncovers the first threat. Counting only the last twelve
    # rook moves would incorrectly force a deviation five turns too early.
    ("4ka3/4a4/8b/9/R8/6B1r/9/4B4/9/3AKA3 w - - 0 78",
     "e2c0 e9d9 a5d5 d9e9 d5c5 e9d9 c5d5 d9e9 d5b5 e9d9 b5d5 d9e9 "
     "d5a5 e9d9 a5d5 d9e9 d5b5 e9d9 b5d5 d9e9 d5c5 e9d9 c5d5 d9e9 "
     "d5b5 e9d9 b5d5 d9e9 d5c5 e9d9 c5d5 d9e9 d5c5 e9d9 c5d5 d9e9",
     "d5a5 d5b5 d5c5", "d5d4"),
    ("1nbak1b2/4a4/5r3/p1p3p1N/7R1/4p4/P1P3P1c/8C/9/2BAKAB2 w - - 3 20",
     "h5h3 i3i5 i6h8 f7g7 h3h5 i5i3 h8i6 g7f7 h5h3 i3i5 i6h8 f7g7",
     "h3h5", "h3h2"),
    ("3ak4/4a4/9/p3R3p/9/1p7/PC2c4/5A2B/4K4/3A3r1 w - - 4 42",
     "b3c3 b4c4 c3b3 c4b4 " * 3,
     "b3c3", "e6e7"),
    ("2bak4/1c7/b2a5/1CN3P1P/9/9/2n6/3A1A3/9/3K5 b - - 46 85",
     "c3b1 d0d1 b1c3 d1d0 " * 3, "c3b1 c3e2", "b8b7"),
    # December 30-31 rejections. Only e4d4 in 8ca02d9c was recorded at
    # submission; other continuations probe the reported rule boundaries.
    # 0058945e: the rook stays on the advisor's file, including on f6f7.
    ("2ba1aC2/4k4/9/4CR2p/4c4/3c4P/P2p5/3A1N3/4K4/5r3 w - - 0 59",
     "f6f5 e5e4 f5f6 e4e5 " * 3, "f6f5 f6f7", "f6g6"),
    # e6686cea: g5g4 still chases the pawn on g2.
    ("4ka3/4a4/b2n5/r8/3R5/p3N4/9/4B2p1/9/2BAKA3 w - - 0 49",
     "d5h5 h2g2 h5g5 a6e6 g5g4 g2h2 g4h4 h2g2 h4g4 g2h2 g4h4 h2g2",
     "h4g4 h4h2", "h4h5"),
    # 8ca02d9c: the checking rook keeps attacking the bishop on c4.
    ("4kc3/4a4/4r4/5P3/9/2B6/9/R8/3K5/9 b - - 0 83",
     "e7e4 a2e2 " + "e4d4 e2d2 d4e4 d2e2 " * 4 + "e4d4 e2d2 d4f4 f6e6 f4e4 d2e2",
     "e4d4 e4f4", "e4e5"),
    # e396a863: two earlier king evasions threaten mate before the rook cycle.
    ("2bk5/6P2/b4a3/2r6/9/9/4R4/9/4A4/4K4 w - - 0 154",
     "e1d2 c6c0 e0e1 c0c1 e1e2 c1c8 e3e9 d9d8 e9e7 d8d9 " + "e7e9 d9d8 e9e7 d8d9 " * 5,
     "e7e9 e7b7", "e7e8"),
    # Non-king blocks preserve chases without adding one (71a39d22, ed2c700e).
    ("2bak4/4a4/9/p4P2p/2C6/9/Pcp5P/4R4/4A4/4KABr1 b - - 0 38",
     "h0h5 c5c6 h5f5 f6g6 b3b6 c6e6 c9e7 g6g7 b6b7 e6c6 f5c5 c6b6 c5c6 b6b4", "c6c4", "e9f9"),
    ("2ba1kbn1/9/2cN1a3/p3R3p/3nC1p2/4r4/P5P1P/4B4/4A4/2BAK4 b - - 0 24",
     "f7e8 e6f6 e8f7 f6e6 " * 6, "f7e8", "c9a7"),
    # 9210abdd: a block in a multi-piece check/chase sequence.
    ("3ak1b2/2c6/3ab4/9/r7p/C4R3/9/3AB4/9/3AK4 b - - 0 59",
     "a5e5 a4a2 e5a5 e2c0 a5c5 c0e2 c5c2 a2a9 e7c9 d0e1 c2a2 a9a4 a2a0 e1d0 c8c0 d0e1 c0c2 e1d0 "
     "c2c0 d0e1 c0c6 e1d0 c6c0 d0e1 c0c1 e1d0 c1c0 d0e1 c0c8 e1d0 a0a2 d0e1 a2a0 e1d0 c8c0 d0e1 c0c8 e1d0",
     "c8c0", "c9a7"),
    # 750010ac: four chases do not add four check/kill turns.
    ("4k4/9/4Na3/9/4c1r2/4R4/9/4B4/4A2p1/4KA3 w - - 0 89",
     "e7c8 e9f9 c8e7 f9e9 " * 2 + "e4f4 g5g8 f4h4 g8g6 " + "e7c8 e9f9 c8e7 f9e9 " * 2
     + "h4h5 g6e6 e7c8 e9d9 h5h4 d9d8 " + "h4d4 d8e8 d4h4 e8d8 " * 4 + "h4d4 d8e8", "d4h4", "c8a9"),
    # 34830620: a single rook resumes after a chase, not after an evasive kill.
    ("3ak1b2/9/3ab4/p3C3p/5R3/2P1c1p2/cr6P/4B3N/4A1C2/4KAB2 b - - 0 36",
     "d9e8 e0d0 b3d3 d0e0 d3c3 e0d0 c3d3 d0e0 d3c3 e0d0 c3d3 d0e0 d3b3 e0d0 "
     "b3b0 d0d1 b0b1 d1d0 b1b0 d0d1 b0b6 e6e5 b6b1 d1d0 b1b0 d0d1 b0b1 d1d0", "b1b0", "e9d9"),
    # 42ecb200: same knight threatens mate after twelve alternating checks.
    ("2ba1a3/C3k4/3Nc4/9/6n2/P4R3/4P4/3AB4/4Kc2r/2BA5 w - - 0 49",
     "d7b8 e8e9 b8d7 e9e8 " * 6, "d7b6", "a8a9"),
    # 24461aaa: switching mover to the cannon is legal.
    ("5k3/9/1c1N5/9/5Cb2/2B6/9/3AB4/4A2n1/4K4 w - - 0 62",
     "d7f6 f9e9 f6d7 e9f9 " * 6, "d7f6", "f5f1"),
    # Server-rejected seventh checks (32761ab4, efee98f1, 8f1a9218).
    # Moving the rook can give a discovered cannon check or a double check.
    ("C3k1b2/4a4/4ba3/1R6p/2pn5/9/2r2n2P/4BN3/4A4/3AK1B2 w - - 0 57",
     "b6b9 e8d9 b9b7 d9e8 b7b9 e8d9 b9b7 d9e8 b7b9 e8d9 b9b7 d9e8",
     "b7b9", "a9a8"),
    ("3akab2/9/1Rn1b2cn/C3p3p/9/9/P3P3P/3C2r2/9/2BAKAB2 w - - 0 20",
     "a6a9 d9e8 b7b9 e8d9 b9b7 d9e8 b7b9 e8d9 b9b7 d9e8 b7b9 e8d9",
     "b9b7 b9b8 b9b0", "b9c9"),
    ("2b1ka3/4a4/4b4/3N3R1/9/1cr3P1P/9/4C4/9/3AKAB2 b - - 0 85",
     "b4b0 d0e1 c4c0 e1d0 c0c6 d0e1 c6c0 e1d0 c0c5 d0e1 c5c0 e1d0",
     "c0c7 c0c1 c0c6", "c0d0"),  # capture
    # 64c5e2cf: the rook checked on the last six, not the first.
    ("2b1k4/4a4/4b4/R7N/2c6/P8/6r1P/4B4/9/4K4 b - - 0 73",
     "c5e5 e2c4 g3e3 e0d0 e3d3 d0e0 d3e3 e0d0 e3d3 d0e0 d3e3 e0d0 e3d3 d0e0",
     "d3e3 d3d0", "e9d9"),
    # Legal seventh checks by a different piece after double or single checks.
    ("5a3/1C1ka4/b3c4/1NR6/2b5p/9/3r4P/B3BA3/5K3/9 w - - 0 79",
     "c6c8 d8d9 c8c9 d9d8 c9c8 d8d9 c8c9 d9d8 c9c8 d8d9 c8c9 d9d8",
     "c9c8 c9d9", "b6c8"),
    ("1R4b2/3ka4/4b1n2/8p/p1p6/4C4/P1r5c/3C5/4A4/2B1KAB2 w - - 0 27",
     "b9b8 d8d9 b8b9 d9d8 " * 3, "b9b8 b9d9", "e4d4"),
    # Actual alternating knight and cannon checks are still allowed through 12.
    ("2bak4/4a4/4b4/5N3/P8/2P5P/3p2n2/4BCn2/9/4K1B2 w - - 0 103",
     "f6g8 e9f9 g8f6 f9e9 " * 6, "f6g8", "f6h7"),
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
            assert wait_for("option name Repetition Rule ") == (
                "option name Repetition Rule type combo default SkyRule var SkyRule")
            wait_for("uciok")
            send("setoption name Repetition Rule value SkyRule")
            send("setoption name Threads value 1")
            send("isready")
            wait_for("readyok")
            for fen, history, risky, safe in CASES:
                prefix, sixth, _ = history.strip().rsplit(" ", 2)
                assert best(fen, prefix, sixth) == sixth, history
                assert best(fen, history, risky) == "(none)", history
                assert best(fen, history, risky + " " + safe) == safe, history
                assert best(fen, history) not in risky.split() + ["(none)"], history

            # Actual continuations: a defended cannon is not chased by a
            # bishop (45916342, e03033ae), and moving the king off the pin
            # does not restart an existing bishop attack (3eb43a6c).
            for fen, history, played in [
                ("4ka3/9/C2Rb4/p3p4/6n2/9/P6r1/5A3/4A4/2B1K1B2 b - - 0 37",
                 "e7c5 a7a8 h3h0 c0e2 h0h8 a8a9 h8a8 a9c9 a8c8 c9a9 c8a8 a9b9", "a8b8"),
                ("r1bakabr1/4c4/1Cn2C2n/p1N1p4/6p1p/2P6/P3P1P1P/4B1Nc1/9/1RBAKA1R1 b - - 0 11",
                 "e8b8 b7a7 b8g8 a7b7 g8b8 b7a7 b8g8 a7b7 h2h6 c4c5 g8b8 b7a7", "b8g8"),
                ("1n2kab2/4a4/4b4/9/2R6/4C4/1r2p4/4B4/9/3AKAB2 b - - 0 32",
                 "e9d9 c5c6 b3d3 f0e1 d3d4 e4e5 d4d5 e5e4 d5e5 e4a4 e5a5 a4e4", "a5e5"),
            ]:
                assert best(fen, history, played) == played, history

            # 3f805e0d and 29af7627: returning by unpinning is not quiet.
            # At the fifth occurrence the search must include a reply, not
            # terminate in a draw. Do not assume any specific evaluation.
            for fen, cycle in [
                ("3k5/4a4/3a5/4c4/9/4C1cN1/5p3/B3B4/4A4/5K3 w - - 0 76", "e4d4 d9e9 d4e4 e9d9 "),
                ("3c1k3/4a4/9/5N3/3N5/1p3n3/9/3A5/4K4/3A5 b - - 0 89", "d9e9 e1d1 e9d9 d1e1 "),
            ]:
                prefix, last = (cycle * 4).strip().rsplit(" ", 1)
                send("ucinewgame")
                send("position fen " + fen + " moves " + prefix)
                send("go depth 2 searchmoves " + last)
                info = wait_for("info depth 2 ")
                assert " pv " + last + " " in info, info
                assert wait_for("bestmove ").split()[1] == last

            # 24195f97: unlike six uninterrupted kills, these include two
            # king evasions. The following cannon move was actually played.
            fen = "3ak4/4a4/9/p3R3p/9/1p7/PC2c4/5A2B/4K4/3A3r1 w - - 4 42"
            history = "b3c3 b4c4 c3b3 c4b4 b3c3 h0h1 e1e0 b4c4 c3b3 h1h0 e0e1 c4b4"
            assert best(fen, history, "b3c3") == "b3c3"
            # abb01402: the bishop block doesn't carry earlier checks.
            fen = "3k2C2/4a3c/2R2a3/9/9/4c3C/2pr4P/3AB4/4A4/2B1K4 w - - 0 59"
            history = ("c7c9 d9d8 c9c8 d8d9 c8c9 d9d8 g9g8 e8d7 c9c8 d8d9 c8c9 d9d8 c9c8 d8d9 c8c4 e4e6 "
                       "i4d4 d9e9 c4c9 e9e8 d4e4 e6b6 c9c8 e8e9 c8c9 e9e8 c9c6 b6b0 c0a2 e8e9 c6e6 e9f9 e4f4 f7e8 e6f6 f9e9 f4e4 e8f7")
            assert best(fen, history, "f6e6") == "f6e6"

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

            # Unlike the king's mate threats in e396a863, an earlier knight
            # chase belongs to the check/chase run. Two movers allow 18.
            fen = "2bkN4/6P2/b4a3/9/2r6/9/4R4/3AK4/9/9 w - - 0 1"
            prefix = "e9d7 c5c8 e3e9 d9d8 e9e7 d8d9 "
            cycle = "e7e9 d9d8 e9e7 d8d9 "
            assert best(fen, prefix + cycle * 5, "e7e9") == "e7e9"
            assert best(fen, prefix + cycle * 7 + "e7e9 d9d8", "e9e7") == "(none)"

            # Server draw: the cannon also chases (the advisor on d0), so
            # there is no unilateral ban on continuing the rook chase.
            fen = "4ka3/4a4/4b4/9/2n3b2/p3p4/9/3AB3B/7R1/3A1K2c w - - 0 61"
            assert best(fen, "h1i1 i0h0 i1h1 h0i0 " * 3, "h1i1") == "h1i1"

            # d5c5 threatens c5c9 mate: exactly twelve single-mover forcing moves.
            fen = "4ka3/4a4/8b/9/3R5/6B1r/9/9/9/2BAKA3 w - - 4 80"
            cycle = "d5c5 e9d9 c5d5 d9e9 "
            assert best(fen, cycle * 5, "d5c5") == "d5c5"
            assert best(fen, cycle * 6, "d5c5") == "(none)"

            # With a rook missing, only the fifth quiet occurrence is a draw.
            # Exercise placement reconstruction on both sides of the boundary.
            fen = "rnbakabnr/9/1c5c1/p1p1p1p1p/9/9/P1P1P1P1P/1C5C1/9/RNBAKABN1 w - - 0 1"
            cycle = "b0c2 b9c7 c2b0 c7b9 "
            for repeats in (2, 3):
                send("ucinewgame")
                send("position fen " + fen + " moves " + cycle * repeats + "b0c2 b9c7 c2b0")
                send("go depth 2 searchmoves c7b9")
                info = wait_for("info depth 2 ")
                assert (" score cp 0 " in info) == (repeats == 3), info
                assert wait_for("bestmove ").split()[1] == "c7b9"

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
