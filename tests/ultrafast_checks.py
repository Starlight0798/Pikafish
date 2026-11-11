#!/usr/bin/env python3
"""Integration checks for experimental knobs and the game-termination arbiter."""
import argparse
import json
import re
from pathlib import Path
from ultrafast_quality import configure, search
from ultrafast_match import START, analyze
from ultrafast_match import Arbiter, configure as match_configure

ROOT = Path(__file__).resolve().parents[1]

def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('baseline', 'candidate', 'network', 'arbiter', 'output'):
        p.add_argument('--' + name, type=Path, required=True)
    args = p.parse_args()
    text = (ROOT / 'src/benchmark.cpp').read_text().split('const std::vector<std::string> Defaults = {')[1].split('};')[0]
    positions = re.findall(r'"([^"\n]+)"', text)
    results = []
    for binary in (args.baseline, args.candidate):
        engine, _, defaults = configure(binary.resolve(), args.network.resolve(), ROOT, 16)
        try:
            rows = [search(engine, fen, 'depth 10') for fen in positions]
            results.append([{'move': row['bestmove'], 'report': row.get('final_report')} for row in rows])
            if binary == args.candidate:
                for name, value in [('UFAspirationGrowth', 64), ('UFHistoryRetention', 640), ('UFQMoveCount', 3), ('UFQFutility', 251), ('UFQuietSort', 4500)]:
                    assert name in defaults
                    engine.send(f'setoption name {name} value {value}')
                    search(engine, positions[0], 'depth 10')
                    engine.send(f'setoption name {name} value {defaults[name]["default"]}')
                    restored = search(engine, positions[0], 'depth 10')
                    assert restored['final_report'] == rows[0]['final_report'] or all(
                        restored['final_report'].get(k) == rows[0]['final_report'].get(k)
                        for k in ('depth', 'seldepth', 'nodes', 'score', 'pv', 'bound'))
        finally:
            engine.close()
    keys = ('depth', 'seldepth', 'nodes', 'score', 'pv', 'bound')
    for i, (left, right) in enumerate(zip(*results)):
        assert left['move'] == right['move'], (i, left, right)
        assert all(left['report'].get(k) == right['report'].get(k) for k in keys), (i, left, right)
    arbiter = Arbiter(args.arbiter.resolve())
    try:
        state = arbiter.query('reset 9/4ck3/9/9/2b6/9/9/B2C4B/9/4K4 w - - 0 1')
        assert state['result'] == 2, state
        arbiter.query('play d2d0')
        state = arbiter.query('play c5e7')
        assert state['result'] == -1 and not state['legal'], state
        arbiter.query('reset rnbakabnr/9/1c5c1/p1p1p1p1p/9/9/P1P1P1P1P/1C5C1/9/RNBAKABNR w - - 0 1')
        for repetition in range(2):
            for move in ('b0c2', 'b9c7', 'c2b0', 'c7b9'):
                state = arbiter.query('play ' + move)
            assert state['result'] == (2 if repetition == 0 else 0), state
    finally:
        arbiter.close()
    for invalid in ({'Threads': 2}, {'UFAspirationDelta': 999}, {'UFQMoveCount': True}):
        try:
            engine = match_configure(args.candidate.resolve(), args.network.resolve(), invalid)
        except ValueError:
            pass
        else:
            engine.close()
            raise AssertionError('Accepted invalid options: ' + str(invalid))
    retained = [match_configure(args.candidate.resolve(), args.network.resolve(), values)
                for values in ({}, {'UFHistoryRetention': 640})]
    history_nodes, moves = [], []
    try:
        for engine in retained:
            engine.send('ucinewgame')
            engine.ready()
        for _ in range(8):
            reports = [analyze(engine, START, moves, 'depth 10') for engine in retained]
            nodes = []
            for _, _, output in reports:
                fields = next(line.split() for line in reversed(output) if line.startswith('info depth ') and ' nodes ' in line)
                nodes.append(int(fields[fields.index('nodes') + 1]))
            history_nodes.append(nodes)
            moves.append(reports[0][0])
        assert history_nodes[0][0] == history_nodes[0][1], history_nodes
        assert any(a != b for a, b in history_nodes[1:]), history_nodes
    finally:
        for engine in retained: engine.close()
    args.output.write_text(json.dumps({'positions': positions, 'results': results, 'history_nodes': history_nodes}, indent=2) + '\n')
    print('PASS: 49-position default equivalence, five knob resets, material/repetition adjudication, parameter validation')

if __name__ == '__main__': main()
