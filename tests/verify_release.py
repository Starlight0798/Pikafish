#!/usr/bin/env python3
"""Verify a native Pikafish release and its adjacent pikafish.nnue.

    python tests/verify_release.py src/pikafish.exe --starts 100 --report release.json
"""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import signal
import subprocess
import sys
import threading
import time


# Independent legal move sets: a3a4 doesn't change Black's opening choices.
OPENING = set("""
    a0a1 a0a2 b0a2 b0c2 c0a2 c0e2 d0e1 e0e1 f0e1 g0e2 g0i2 h0g2 h0i2 i0i1 i0i2
    b2a2 b2c2 b2d2 b2e2 b2f2 b2g2 b2b1 b2b3 b2b4 b2b5 b2b6 b2b9
    h2c2 h2d2 h2e2 h2f2 h2g2 h2i2 h2h1 h2h3 h2h4 h2h5 h2h6 h2h9
    a3a4 c3c4 e3e4 g3g4 i3i4
""".split())
FLIP = str.maketrans("0123456789", "9876543210")
POSITIONS = {
    "startpos": OPENING,
    "startpos moves a3a4": {move.translate(FLIP) for move in OPENING},
    "fen 4k4/9/9/9/4p4/9/9/4r4/9/4K4 w - - 0 1": {"e0d0", "e0f0"},
}
BENCH = "bench 32 1 13 default depth"
ERROR = re.compile(r"\b(?:error|unknown command|no such option|invalid move)\b", re.I)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class UCI:
    def __init__(self, proc):
        self.proc = proc
        self.output = queue.Queue()
        # Windows pipes can't be polled with select().
        threading.Thread(target=self.read_output, daemon=True).start()

    def read_output(self):
        try:
            for line in self.proc.stdout:
                self.output.put(line.strip())
        finally:
            self.output.put(None)

    def send(self, command):
        print(command, file=self.proc.stdin, flush=True)

    def until(self, pattern, timeout=30, reject_control=True):
        deadline = time.monotonic() + timeout
        lines = []
        while True:
            remaining = deadline - time.monotonic()
            try:
                if remaining <= 0:
                    raise queue.Empty
                line = self.output.get(timeout=remaining)
            except queue.Empty:
                raise TimeoutError(f"timeout waiting for {pattern}: {lines[-3:]}") from None
            if line is None:
                raise RuntimeError(f"EOF before {pattern}: {lines[-3:]}")
            if ERROR.search(line):
                raise RuntimeError(line)
            lines.append(line)
            if re.fullmatch(pattern, line):
                return lines
            if reject_control and line.startswith(("bestmove", "readyok", "uciok")):
                raise RuntimeError(f"unexpected {line!r} waiting for {pattern}")

    def ready(self):
        self.send("isready")
        self.until("readyok")

    def search(self, position, threads, stop=False):
        self.send("position " + position)
        self.send("go infinite" if stop else "go depth 5")
        progress = r"info depth [1-9]\d* .*\bnodes [1-9]\d*\b.*"
        lines = self.until(progress)
        if not any(re.match(rf"info string Using {threads} threads?\b", s) for s in lines):
            raise RuntimeError(f"expected search with {threads} thread(s): {lines}")
        if stop:
            self.send("stop")
        lines += self.until(r"bestmove .*", timeout=10 if stop else 30)
        if not stop and not any(s.startswith("info depth 5 ") for s in lines):
            raise RuntimeError(f"search ended before depth 5: {lines[-2:]}")
        match = re.fullmatch(r"bestmove (\S+)(?: ponder [a-i][0-9][a-i][0-9])?", lines[-1])
        if not match or match[1] not in POSITIONS[position]:
            raise RuntimeError(f"illegal response for {position}: {lines[-1]}")
        return match[1]


@contextmanager
def session(engine, report):
    with subprocess.Popen([str(engine)], cwd=engine.parent, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          encoding="utf-8", errors="replace") as proc:
        try:
            uci = UCI(proc)
            uci.send("uci")
            hello = uci.until("uciok")
            names = [s[8:].strip() for s in hello if s.startswith("id name ")]
            if len(names) != 1 or not names[0] or report["engine_name"] not in (None, names[0]):
                raise RuntimeError(f"missing or inconsistent UCI id name: {names}")
            report["engine_name"] = names[0]
            if "option name EvalFile type string default pikafish.nnue" not in hello:
                raise RuntimeError("expected default EvalFile pikafish.nnue")
            for option, maximum in (("Threads", 8), ("Hash", 512)):
                pattern = rf"option name {option} type spin default \d+ min (\d+) max (\d+)"
                bounds = re.findall(pattern, "\n".join(hello))
                if not bounds or int(bounds[0][0]) > 1 or int(bounds[0][1]) < maximum:
                    raise RuntimeError(f"missing or insufficient {option} range: {bounds}")
            uci.ready()
            yield uci
            uci.send("quit")
            if proc.wait(timeout=10) != 0:
                raise RuntimeError(f"engine exited with code {proc.returncode}")
        finally:
            if proc.poll() is None:
                proc.kill()


def bench(engine, report):
    # An explicit one-thread setting keeps the signature independent of build defaults.
    with subprocess.Popen([str(engine)], cwd=engine.parent, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          encoding="utf-8", errors="replace") as proc:
        try:
            uci = UCI(proc)
            uci.send("uci")
            hello = uci.until("uciok")
            uci.send("setoption name Threads value 1")
            uci.send("setoption name Hash value 16")
            uci.ready()
            uci.send(BENCH)
            lines = uci.until(r"Nodes/second *: *[1-9]\d*", timeout=180,
                               reject_control=False)
            uci.send("quit")
            if proc.wait(timeout=10) != 0:
                raise RuntimeError(f"engine exited with code {proc.returncode}")
        finally:
            if proc.poll() is None:
                proc.kill()
    output = "\n".join(lines)
    if ERROR.search(output):
        raise RuntimeError(f"bench reported an error: {output[-1000:]}")
    for key, label in (("nodes", "Nodes searched"), ("nps", "Nodes/second")):
        values = re.findall(rf"^{label} *: *(\d+) *$", output, re.M)
        if len(values) != 1 or int(values[0]) <= 0:
            raise RuntimeError(f"invalid {label}: {values}")
        report[key] = int(values[0])
    if report["nodes"] != report["expected_nodes"]:
        raise RuntimeError(f"expected {report['expected_nodes']} nodes, got {report['nodes']}")


def sky_chase(engine):
    # Ignore PYTHONOPTIMIZE: the existing regression suite uses assert for its tests.
    script = Path(__file__).resolve().with_name("sky_chase.py")
    with subprocess.Popen([sys.executable, "-I", str(script), str(engine)], cwd=engine.parent,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          start_new_session=os.name != "nt", encoding="utf-8",
                          errors="replace") as proc:
        try:
            output, _ = proc.communicate(timeout=120)
        except subprocess.TimeoutExpired:
            # Kill the engine as well as the Python driver.
            if os.name == "nt":
                cleanup = subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                         timeout=10, capture_output=True, text=True)
                if cleanup.returncode != 0:
                    proc.kill()
                    raise RuntimeError(f"taskkill failed: {cleanup.stderr.strip()}")
            else:
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)
            raise
        if proc.returncode or "SkyRule chase guard: OK" not in output.splitlines():
            raise RuntimeError(f"exit {proc.returncode}: {output[-1500:]}")


def verify(args, report):
    engine = args.engine.resolve()
    report["sha256"] = sha256(engine)
    report["nnue_sha256"] = sha256(engine.with_name("pikafish.nnue"))
    for i in range(args.starts):
        report["stage"] = f"startup {i + 1}/{args.starts}"
        with session(engine, report):
            pass
        report["starts"] += 1

    report["stage"] = "search"
    with session(engine, report) as uci:
        configs = [(1, 16)] if args.smoke else [(1, 16), (2, 64), (4, 256), (8, 512)]
        for threads, size in configs:
            report["stage"] = f"Threads={threads} Hash={size}"
            uci.send(f"setoption name Threads value {threads}")
            uci.send(f"setoption name Hash value {size}")
            uci.send("ucinewgame")
            uci.ready()
            moves = {}
            for position in (["startpos"] if args.smoke else POSITIONS):
                moves[position] = uci.search(position, threads)
            if not args.smoke:
                moves["stop"] = uci.search("startpos", threads, stop=True)
                uci.ready()
            report["searches"].append({"threads": threads, "hash_mb": size, "moves": moves})

    report["stage"] = BENCH
    bench(engine, report)
    if not args.smoke:
        report["stage"] = "sky_chase.py"
        sky_chase(engine)
        report["sky_chase"] = True
    report["stage"] = "complete"
    report["passed"] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", type=Path)
    parser.add_argument("--starts", type=int, default=100)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--expected-nodes", type=int, default=2284296)
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    report = {
        "mode": "smoke" if args.smoke else "full", "passed": False, "stage": "setup",
        "starts": 0, "requested_starts": args.starts, "engine_name": None,
        "sha256": None, "nnue_sha256": None, "searches": [], "sky_chase": None,
        "nodes": None, "expected_nodes": args.expected_nodes, "nps": None, "errors": [],
    }
    try:
        if args.starts < 1 or args.expected_nodes < 1:
            raise ValueError("--starts and --expected-nodes must be positive")
        verify(args, report)
    except Exception as exc:
        error = f"{report['stage']}: {exc}"
        report["errors"].append(error)
        print(error, file=sys.stderr)
    try:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"cannot write report: {exc}", file=sys.stderr)
        return 1
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
