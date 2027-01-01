#!/usr/bin/env python3
"""Drive a single instrumented Pikafish from the profile-build directory."""

import queue
import re
import subprocess
import sys
import threading
import time


MOVE = r"[a-i][0-9][a-i][0-9]"
ERROR = re.compile(r"\b(error|fatal|unknown command|no such option|invalid|illegal|rejected|failed|"
                   r"libgcov|LLVM Profile Warning)\b", re.I)
MIDGAME = "fen r1ba1a3/4kn3/2n1b4/pNp1p1p1p/4c4/6P2/P1P2R2P/1CcC5/9/2BAKAB2 w - - 0 1"
ENDGAME = "fen 4ka3/3Pa4/r6R1/2C4C1/9/9/8n/9/4p3r/3K3R1 w - - 0 1"
OPENING = "startpos moves h2e2 h9g7 h0g2 i9h9"
# Six consecutive chases and replies, from tests/sky_chase.py. A bare FEN
# would not exercise the history-dependent exclusion of the seventh chase.
CHASES = (
    ("fen 2bak4/1c1ra4/2n1b4/pRPNp2Np/9/4Pn3/P3cC2P/6r2/7R1/2BAKAB2 b - - 6 20 moves"
     " g2g3 h1f1 g3g6 f1h1" + " g6g3 h1f1 g3g6 f1h1" * 2, "g6g3 f4h3 f4h5 c7a8", "b8c8"),
    ("fen 4k4/9/2N1b4/9/4n1b2/4C4/5n3/4B4/4A4/5K3 b - - 46 89 moves"
     + " f3g1 e2g0 g1f3 g0e2" * 3, "f3g1 f3d2 f3d4", "g5i7"),
)


class UCI:
    def __init__(self, proc):
        self.proc = proc
        self.lines = queue.Queue()
        # Windows pipes don't support select(). Drain stderr as well, including
        # profiling runtime diagnostics emitted during normal process exit.
        threading.Thread(target=self.read_output, daemon=True).start()

    def read_output(self):
        try:
            for line in self.proc.stdout:
                self.lines.put(line.strip())
        except OSError as error:
            self.lines.put(f"Output error: {error}")
        finally:
            self.lines.put(None)

    def send(self, command):
        print(f"> {command}", flush=True)
        print(command, file=self.proc.stdin, flush=True)

    def until(self, pattern, timeout=60, bench=False):
        deadline = time.monotonic() + timeout
        last = None
        while True:
            remaining = deadline - time.monotonic()
            try:
                if remaining <= 0:
                    raise queue.Empty
                line = self.lines.get(timeout=remaining)
            except queue.Empty:
                raise TimeoutError(f"waiting for {pattern or 'exit'}, last output: {last}") from None
            if line is None:
                if pattern is None:
                    return
                raise RuntimeError(f"EOF before {pattern}, last output: {last}")
            if ERROR.search(line):
                raise RuntimeError(line)
            if pattern and re.fullmatch(pattern, line):
                return line
            if line.startswith(("uciok", "readyok", "info string wb")) or (
                    not bench and line.startswith("bestmove")):
                raise RuntimeError(f"unexpected {line!r} waiting for {pattern}")
            last = line

    def progress(self, depth=r"[1-9]\d*", pv=1):
        self.until(rf"info depth {depth} .*\bmultipv {pv} .*\bnodes [1-9]\d*\b.*")

    def bestmove(self, expected=MOVE):
        return self.until(rf"bestmove {expected}(?: ponder {MOVE})?").split()[1]

    def search(self, position, limits, **progress):
        self.send("position " + position)
        self.send("go " + limits)
        self.progress(**progress)
        return self.bestmove()


def ordinary(uci):
    # Keep the entire built-in suite as the broad, single-threaded baseline.
    uci.send("bench")
    print(uci.until(r"Nodes searched\s*:\s*[1-9]\d*", timeout=300, bench=True))
    print(uci.until(r"Nodes/second\s*:\s*[1-9]\d*"))
    uci.send("setoption name Threads value 1")
    uci.send("setoption name Hash value 64")
    uci.send("ucinewgame")
    uci.send("isready")
    uci.until("readyok")
    uci.search("startpos", "depth 12", depth=12)
    uci.search(MIDGAME, "nodes 250000")
    uci.search(ENDGAME, "nodes 150000")
    uci.send("setoption name MultiPV value 3")
    uci.search(OPENING, "depth 10", depth=10, pv=3)
    uci.send("setoption name MultiPV value 1")
    for position, forbidden, safe in CHASES:
        uci.send("position " + position)
        uci.send(f"go depth 6 searchmoves {forbidden} {safe}")
        uci.progress(depth=6)
        uci.bestmove(safe)
        if uci.search(position, "nodes 50000") in forbidden.split():
            raise RuntimeError(f"SkyRule allowed a forbidden chase: {position}")

    # Exercise time management with a fixed virtual clock, not host-speed sleeps.
    uci.send("setoption name nodestime value 1000")
    uci.send("ucinewgame")
    uci.search(OPENING, "wtime 4000 btime 4000 winc 50 binc 50")
    uci.send("setoption name Threads value 4")
    uci.send("ucinewgame")
    uci.search(MIDGAME, "movetime 150")
    uci.search("startpos", "nodes 250000")
    uci.send("setoption name nodestime value 0")
    uci.send("setoption name Ponder value true")
    uci.send("position " + OPENING)
    uci.send("go ponder movetime 100")
    uci.progress(depth=6)
    uci.send("ponderhit")
    uci.bestmove()


def start_ponder(uci, seq, *, single=False):
    uci.send("ucinewgame")
    uci.send("position startpos")
    if single:
        uci.send(f"wbsingle id {seq} primary b2b9 go movetime 75")
        uci.until(f"info string wbsingle id {seq} ready")
    else:
        uci.send(f"wbponder id {seq} primary b2b9 secondary h2h9 movetime 75")
        uci.until(f"info string wbponder id {seq} ready primary 3 secondary 1")
    uci.progress(depth=6)


def workbench(uci):
    uci.send("setoption name WB_DualPonderV1 value true")
    uci.send("setoption name WB_AtomicMissV1 value true")
    uci.send("isready")
    uci.until("readyok")
    for seq, branch in enumerate((1, 2, 0), 1):
        start_ponder(uci, seq)
        uci.send(f"wbponderhit id {seq} branch {branch}" if branch else "stop")
        if branch == 2:
            uci.until(f"info string wbponder id {seq} selected branch 2")
        uci.bestmove()

    start_ponder(uci, 4, single=True)
    uci.send("ponderhit")
    uci.bestmove()

    for seq, single in ((5, True), (6, False)):
        start_ponder(uci, seq, single=single)
        uci.send(f"wbmiss id {seq} actual h2e2 go depth 6")
        uci.until(f"info string wbmiss id {seq} ready")
        uci.progress(depth=6)
        uci.bestmove()


def train(command):
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, encoding="utf-8", errors="replace") as proc:
        try:
            uci = UCI(proc)
            uci.send("uci")
            required = {"option name WB_DualPonderV1 type check default false",
                        "option name WB_AtomicMissV1 type check default false"}
            while required:
                required.remove(uci.until("|".join(required)))
            uci.until("uciok")
            ordinary(uci)
            workbench(uci)
            uci.send("quit")
            uci.until(None, timeout=30)
            if proc.wait(timeout=10):
                raise RuntimeError(f"engine exited with code {proc.returncode}")
        finally:
            if proc.poll() is None:
                proc.kill()
    print("Mixed PGO training complete")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("usage: mixed_pgo.py [RUN_PREFIX ...] ENGINE")
    train(sys.argv[1:])
