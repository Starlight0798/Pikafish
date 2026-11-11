#!/usr/bin/env python3
"""Measure UCI movetime latency; this is a timing probe, not an Elo test."""

import argparse
import hashlib
import json
import math
import platform
import queue
import random
import re
import subprocess
import threading
import time
from pathlib import Path


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class Engine:
    def __init__(self, binary, cwd):
        self.process = subprocess.Popen(
            [str(binary)], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        self.lines = queue.Queue()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        for line in self.process.stdout:
            self.lines.put((time.perf_counter_ns(), line.rstrip()))
        self.lines.put((time.perf_counter_ns(), None))

    def send(self, command):
        self.process.stdin.write(command + "\n")
        self.process.stdin.flush()

    def until(self, prefix, timeout=30):
        deadline = time.monotonic() + timeout
        output = []
        while True:
            stamp, line = self.lines.get(timeout=max(0.001, deadline - time.monotonic()))
            if line is None:
                raise RuntimeError("Engine exited before " + prefix + ": " + "\n".join(output))
            output.append(line)
            if line.startswith(prefix):
                return stamp, output
            if time.monotonic() >= deadline:
                raise TimeoutError("Engine did not send " + prefix)

    def ready(self):
        self.send("isready")
        self.until("readyok")

    def close(self):
        if self.process.poll() is None:
            try:
                self.send("quit")
            except (BrokenPipeError, OSError):
                pass
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.reader.join(timeout=1)
        for stream in (self.process.stdin, self.process.stdout):
            try:
                stream.close()
            except (BrokenPipeError, OSError):
                pass


def percentile(values, quantile):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * quantile) - 1)]


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--network", type=Path, default=root / "src/pikafish.nnue")
    parser.add_argument("--times", nargs="+", type=int, default=[10, 20, 50])
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--hash", type=int, default=16)
    parser.add_argument("--seed", type=int, default=20261110)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.repeats < 1 or args.hash < 1 or any(t < 1 for t in args.times):
        parser.error("times, repeats and hash must be positive")
    binary, network = args.engine.resolve(), args.network.resolve()
    # Use the upstream benchmark's 49 default positions, including check/evasion cases.
    source = (root / "src/benchmark.cpp").read_text()
    defaults = source.split("const std::vector<std::string> Defaults = {", 1)[1].split("};", 1)[0]
    positions = re.findall(r'"([^"\n]+)"', defaults)
    if not positions:
        raise RuntimeError("No default benchmark positions found")
    jobs = [(ms, rep, index) for ms in args.times for rep in range(args.repeats)
            for index in range(len(positions))]
    random.Random(args.seed).shuffle(jobs)
    rows = []
    engine = Engine(binary, root / "src")
    try:
        engine.send("uci")
        _, identity = engine.until("uciok")
        for name, value in [("Threads", 1), ("Hash", args.hash), ("MultiPV", 1),
                            ("Ponder", "false"), ("EvalFile", network)]:
            engine.send(f"setoption name {name} value {value}")
        engine.ready()
        engine.send("position startpos")
        engine.send("go depth 5")
        engine.until("bestmove ")  # Load network and warm code before measuring.
        for ms, rep, index in jobs:
            engine.send("ucinewgame")  # Independent positions; clear TT/history, outside timing.
            engine.ready()
            engine.send("position fen " + positions[index])
            engine.ready()
            start = time.perf_counter_ns()
            engine.send(f"go movetime {ms}")
            end, output = engine.until("bestmove ")
            infos = [line for line in output if line.startswith("info depth ")]
            if not infos:
                raise RuntimeError("Search returned no depth information: " + "\n".join(output))
            fields = infos[-1].split()
            row = {"movetime_ms": ms, "repeat": rep, "position_index": index,
                   "wall_ms": (end - start) / 1e6, "bestmove": output[-1].split()[1]}
            for field in ["depth", "seldepth", "nodes", "time", "nps"]:
                if field in fields:
                    row["reported_" + field] = int(fields[fields.index(field) + 1])
            rows.append(row)
    finally:
        engine.close()
    summary = []
    for ms in args.times:
        group = [r for r in rows if r["movetime_ms"] == ms]
        wall = [r["wall_ms"] for r in group]
        summary.append({"movetime_ms": ms, "samples": len(group),
                        "wall_p50_ms": percentile(wall, 0.50),
                        "wall_p95_ms": percentile(wall, 0.95),
                        "wall_p99_ms": percentile(wall, 0.99), "wall_max_ms": max(wall),
                        "over_budget_plus_2ms": sum(v > ms + 2 for v in wall),
                        "reported_depth_p50": percentile([r["reported_depth"] for r in group], 0.5),
                        "reported_nodes_p50": percentile([r["reported_nodes"] for r in group], 0.5)})
    result = {"engine": str(binary), "engine_sha256": sha256(binary),
              "network": str(network), "network_sha256": sha256(network),
              "identity": identity, "platform": platform.platform(),
              "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
              "source_diff": subprocess.check_output(["git", "diff", "HEAD", "--", "src"], cwd=root, text=True),
              "hash_mb": args.hash, "threads": 1, "multipv": 1, "ponder": False,
              "warmup_depth": 5, "reset_between_positions": True,
              "seed": args.seed, "positions": positions, "summary": summary, "samples": rows}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    print("Saved:", args.output)


if __name__ == "__main__":
    main()
