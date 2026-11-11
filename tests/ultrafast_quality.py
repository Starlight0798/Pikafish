#!/usr/bin/env python3
"""Screen search knobs at fixed movetime using a stronger-search proxy, not Elo."""

import argparse
import json
import platform
import random
import re
import statistics
import subprocess
import time
from pathlib import Path

from ultrafast_probe import Engine, percentile, sha256


def search(engine, fen, limit, move=None):
    engine.send("ucinewgame")
    engine.ready()
    engine.send("position fen " + fen)
    engine.ready()
    start = time.perf_counter_ns()
    # Restricted root searches keep every move's UCI cp normalized to the SAME
    # original position. The budget includes the forced root and its subtree.
    engine.send("go " + limit + (" searchmoves " + move if move else ""))
    end, output = engine.until("bestmove ", timeout=120)
    result = {"bestmove": output[-1].split()[1], "wall_ms": (end - start) / 1e6}
    reports = []
    for line in output:
        if not line.startswith("info depth "):
            continue
        fields = line.split()
        if "score" not in fields:
            continue
        index = fields.index("score")
        report = {"score": {"unit": fields[index + 1], "value": int(fields[index + 2])},
                  "bound": "lower" if "lowerbound" in fields else
                           "upper" if "upperbound" in fields else "exact"}
        if "pv" in fields:
            report["pv"] = fields[fields.index("pv") + 1:]
        for name in ("depth", "seldepth", "nodes", "time"):
            if name in fields:
                report[name] = int(fields[fields.index(name) + 1])
        reports.append(report)
    if reports:
        result["final_report"] = reports[-1]
        exact = next((r for r in reversed(reports) if r["bound"] == "exact"), None)
        if exact:
            result["last_exact_report"] = exact
        # Never silently substitute an older exact score for a final bound.
        if reports[-1]["bound"] == "exact":
            result["score"] = reports[-1]["score"]
        else:
            result["uncertain"] = True
        result["terminal"] = result["bestmove"] in ("(none)", "0000")
    return result


def outcome(score):
    if score is None:
        return None
    if score["unit"] == "cp":
        return 0
    # At a terminal root, mate 0 means the side to move has lost.
    return 1 if score["value"] > 0 else -1


def configure(binary, network, root, hash_mb):
    engine = Engine(binary, root / "src")
    try:
        engine.send("uci")
        _, identity = engine.until("uciok")
        defaults = {}
        for line in identity:
            match = re.fullmatch(r"option name (UF\w+) type spin default (-?\d+) min (-?\d+) max (-?\d+)", line)
            if match:
                name, value, lower, upper = match.groups()
                defaults[name] = {"default": int(value), "min": int(lower), "max": int(upper)}
        for name, value in [("Threads", 1), ("Hash", hash_mb), ("MultiPV", 1),
                            ("Ponder", "false"), ("nodestime", 0), ("EvalFile", network)]:
            engine.send(f"setoption name {name} value {value}")
        engine.ready()
        engine.send("position startpos")
        engine.send("go depth 5")
        engine.until("bestmove ")
        return engine, identity, defaults
    except BaseException:
        engine.close()
        raise


def save(path, result):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path)


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", type=Path, required=True, help="ULTRAFAST_TUNE build")
    parser.add_argument("--reference-engine", type=Path, required=True, help="Original constant baseline")
    parser.add_argument("--network", type=Path, required=True)
    parser.add_argument("--candidates", type=Path, required=True, help="JSON list of name/options objects")
    parser.add_argument("--positions", type=Path, help="Optional JSON list of Xiangqi FENs")
    parser.add_argument("--times", nargs="+", type=int, default=[10, 20, 50])
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--reference-nodes", type=int, default=500000)
    evaluation = parser.add_mutually_exclusive_group()
    evaluation.add_argument("--evaluation-nodes", type=int, help="Budgeted alternative; final bounds remain unresolved")
    evaluation.add_argument("--evaluation-depth", type=int, help="Complete this depth (default: 18)")
    parser.add_argument("--rescore", type=Path, help="Reuse compatible saved references/samples; repeat only move evaluation")
    parser.add_argument("--hash", type=int, default=16)
    parser.add_argument("--seed", type=int, default=20261110)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.evaluation_nodes is None and args.evaluation_depth is None:
        args.evaluation_depth = 18
    budgets = [v for v in (args.evaluation_nodes, args.evaluation_depth) if v is not None]
    if any(v < 1 for v in [*args.times, args.repeats, args.reference_nodes, *budgets, args.hash]):
        parser.error("times, repeats, node budgets and hash must be positive")
    if len(set(args.times)) != len(args.times):
        parser.error("times must be distinct")
    binary, reference_binary, network = (p.resolve() for p in
                                         (args.engine, args.reference_engine, args.network))
    if args.positions:
        positions = json.loads(args.positions.read_text())
    else:
        source = (root / "src/benchmark.cpp").read_text()
        defaults = source.split("const std::vector<std::string> Defaults = {", 1)[1].split("};", 1)[0]
        positions = re.findall(r'"([^"\n]+)"', defaults)
    if not isinstance(positions, list) or not positions or any(not isinstance(p, str) or not p for p in positions):
        parser.error("positions must be a nonempty list of FEN strings")
    # Baseline uses this same tunable binary; defaults are restored before EVERY job.
    candidates = [{"name": "baseline", "options": {}}] + json.loads(args.candidates.read_text())
    names = [c["name"] for c in candidates]
    if len(set(names)) != len(names):
        parser.error("candidate names must be distinct and cannot be baseline")
    engine = reference = None
    try:
        engine, identity, knobs = configure(binary, network, root, args.hash)
        reference, reference_identity, _ = configure(reference_binary, network, root, args.hash)
        if not knobs:
            parser.error("engine exposes no UF options; build with ULTRAFAST_TUNE")
        for candidate in candidates:
            for name, value in candidate["options"].items():
                if name not in knobs or not isinstance(value, int) or isinstance(value, bool):
                    parser.error(f"unknown knob or noninteger value: {name}={value}")
                if not knobs[name]["min"] <= value <= knobs[name]["max"]:
                    parser.error(f"out-of-range knob: {name}={value}")
        result = {
            "status": "running", "purpose": "cold-position diagnostic; no Elo or win-rate claim",
            "engine": str(binary), "engine_sha256": sha256(binary), "identity": identity,
            "reference_engine": str(reference_binary), "reference_sha256": sha256(reference_binary),
            "reference_identity": reference_identity, "network": str(network), "network_sha256": sha256(network),
            "platform": platform.platform(), "threads": 1, "hash_mb": args.hash,
            "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
            "source_diff": subprocess.check_output(["git", "diff", "HEAD", "--", "src"], cwd=root, text=True),
            "times_ms": args.times, "repeats": args.repeats, "seed": args.seed,
            "evaluation_method": "original-root searchmoves; final exact reports only; common cp subset",
            "reference_nodes": args.reference_nodes, "evaluation_nodes": args.evaluation_nodes,
            "evaluation_depth": args.evaluation_depth,
            "reset_between_positions": True, "knobs": knobs, "candidates": candidates,
            "positions": positions, "references": [], "samples": [], "evaluations": [],
        }
        provenance = ("platform", "source_commit", "source_diff", "engine", "reference_engine", "network",
                      "identity", "reference_identity")
        result["sampling_metadata"] = {key: result[key] for key in provenance}
        result["evaluation_metadata"] = dict(result["sampling_metadata"])
        if args.rescore:
            prior = json.loads(args.rescore.read_text())
            for key in ("engine_sha256", "reference_sha256", "network_sha256", "positions",
                        "threads", "hash_mb", "candidates", "knobs", "times_ms", "repeats",
                        "seed", "reference_nodes", "reset_between_positions"):
                if prior.get(key) != result[key]:
                    parser.error(f"saved run differs in {key}")
            expected = {(i, ms, rep, c["name"]) for i in range(len(positions))
                        for ms in args.times for rep in range(args.repeats) for c in candidates}
            actual = [(r["position_index"], r["movetime_ms"], r["repeat"], r["candidate"])
                      for r in prior["samples"]]
            if set(actual) != expected or len(actual) != len(expected) or len(prior["references"]) != len(positions):
                parser.error("saved run does not contain every reference and candidate sample")
            result["references"] = prior["references"]
            derived = {"reference_gap_cp", "gain_vs_baseline_cp", "outcome_change_vs_baseline",
                       "outcome_change_vs_reference", "evaluation_unresolved", "reference_evaluation_unresolved"}
            result["samples"] = [{k: v for k, v in r.items() if k not in derived} for r in prior["samples"]]
            result["samples_reused_from"] = str(args.rescore.resolve())
            result["sampling_metadata"] = prior.get("sampling_metadata", {key: prior[key] for key in provenance})
            # Top-level environment fields continue to describe the timed samples.
            result.update(result["sampling_metadata"])
        # Fixed-node reference searches use an unchanged binary and deterministic fresh histories.
        for index, fen in enumerate(positions if not args.rescore else []):
            row = search(reference, fen, f"nodes {args.reference_nodes}")
            if row["bestmove"] in ("(none)", "0000"):
                raise RuntimeError(f"Terminal reference position {index}; remove it from the input")
            row["position_index"] = index
            result["references"].append(row)
        save(args.output, result)
        print(f"Reference moves ready: {len(positions)}", flush=True)
        # Position/time/repetition form a block; randomize candidate order within each block.
        rng = random.Random(args.seed)
        blocks = [(index, ms, rep) for index in range(len(positions))
                  for ms in args.times for rep in range(args.repeats)]
        if args.rescore:
            blocks = []
        rng.shuffle(blocks)
        for block_index, (index, ms, rep) in enumerate(blocks):
            order = list(candidates)
            rng.shuffle(order)
            for candidate in order:
                for name, spec in knobs.items():
                    value = candidate["options"].get(name, spec["default"])
                    engine.send(f"setoption name {name} value {value}")
                row = search(engine, positions[index], f"movetime {ms}")
                if row["bestmove"] in ("(none)", "0000"):
                    raise RuntimeError(f"No candidate move at position {index}: {candidate['name']}")
                row.update({"candidate": candidate["name"], "position_index": index,
                            "movetime_ms": ms, "repeat": rep,
                            "reference_agreement": row["bestmove"] == result["references"][index]["bestmove"]})
                result["samples"].append(row)
            if (block_index + 1) % 25 == 0:
                save(args.output, result)
                print(f"Candidate blocks: {block_index + 1}/{len(blocks)}", flush=True)
        save(args.output, result)
        # Re-evaluate every move at the ORIGINAL root with searchmoves and the
        # same depth or node limit. Root cp scaling is identical across moves.
        required = {(r["position_index"], r["bestmove"]) for r in result["samples"] + result["references"]}
        evaluations = {}
        for index, move in sorted(required):
            limit = f"depth {args.evaluation_depth}" if args.evaluation_depth else f"nodes {args.evaluation_nodes}"
            value = search(reference, positions[index], limit, move=move)
            if value["bestmove"] != move:
                raise RuntimeError(f"Restricted search did not return {move}: {value}")
            row = {"position_index": index, "move": move, "restricted_search": value}
            if "score" in value:
                row["root_score"] = value["score"]
            result["evaluations"].append(row)
            evaluations[index, move] = row.get("root_score")
        baseline = {(r["position_index"], r["movetime_ms"], r["repeat"]): r
                    for r in result["samples"] if r["candidate"] == "baseline"}
        for row in result["samples"]:
            index = row["position_index"]
            score = evaluations[index, row["bestmove"]]
            refscore = evaluations[index, result["references"][index]["bestmove"]]
            baserow = baseline[index, row["movetime_ms"], row["repeat"]]
            basescore = evaluations[index, baserow["bestmove"]]
            if score and refscore and score["unit"] == refscore["unit"] == "cp":
                row["reference_gap_cp"] = refscore["value"] - score["value"]
            if score and basescore and score["unit"] == basescore["unit"] == "cp":
                row["gain_vs_baseline_cp"] = score["value"] - basescore["value"]
            if score and basescore:
                row["outcome_change_vs_baseline"] = outcome(score) - outcome(basescore)
            else:
                row["evaluation_unresolved"] = True
            if score and refscore:
                row["outcome_change_vs_reference"] = outcome(score) - outcome(refscore)
            else:
                row["reference_evaluation_unresolved"] = True
        # Use an identical subset for cp means across ALL candidates. Mate and
        # uncertain evaluations have separate counts and cannot vanish as cp gains.
        common = set(baseline)
        for row in result["samples"]:
            if "gain_vs_baseline_cp" not in row or "reference_gap_cp" not in row:
                common.discard((row["position_index"], row["movetime_ms"], row["repeat"]))
        result["summary"] = []
        for ms in args.times:
            for candidate in candidates:
                group = [r for r in result["samples"] if r["movetime_ms"] == ms
                         and r["candidate"] == candidate["name"]]
                cp_group = [r for r in group if (r["position_index"], ms, r["repeat"]) in common]
                gains = [r["gain_vs_baseline_cp"] for r in cp_group]
                gaps = [r["reference_gap_cp"] for r in cp_group]
                summary = {
                    "movetime_ms": ms, "candidate": candidate["name"], "samples": len(group),
                    "reference_agreement": statistics.mean(r["reference_agreement"] for r in group),
                    "cp_comparable_samples": len(gains),
                    "mean_gain_vs_baseline_cp": statistics.mean(gains) if gains else None,
                    "mean_reference_gap_cp": statistics.mean(gaps) if gaps else None,
                    "mate_regressions_vs_baseline": sum(r.get("outcome_change_vs_baseline", 0) < 0 for r in group),
                    "mate_improvements_vs_baseline": sum(r.get("outcome_change_vs_baseline", 0) > 0 for r in group),
                    "mate_regressions_vs_reference": sum(r.get("outcome_change_vs_reference", 0) < 0 for r in group),
                    "unresolved_vs_baseline": sum(r.get("evaluation_unresolved", False) for r in group),
                    "unresolved_vs_reference": sum(r.get("reference_evaluation_unresolved", False) for r in group),
                    "resolved_vs_reference": sum("outcome_change_vs_reference" in r for r in group),
                    "reference_gap_samples": len(gaps),
                    "proxy_losses_ge_100cp": sum(g >= 100 for g in gaps),
                    "wall_p50_ms": percentile([r["wall_ms"] for r in group], 0.5),
                    "wall_p95_ms": percentile([r["wall_ms"] for r in group], 0.95),
                    "over_budget_plus_2ms": sum(r["wall_ms"] > ms + 2 for r in group),
                }
                result["summary"].append(summary)
        result["status"] = "complete"
        save(args.output, result)
        print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
        print("Saved:", args.output)
    finally:
        if engine:
            engine.close()
        if reference:
            reference.close()


if __name__ == "__main__":
    main()
