#!/usr/bin/env python3
"""Integration checks for SkyRule UCI selection, search, and default equivalence."""
import argparse
import json
import re
from pathlib import Path
from ultrafast_probe import Engine, sha256


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine', type=Path, required=True)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--network', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    text = (root / 'src/benchmark.cpp').read_text().split('const std::vector<std::string> Defaults = {', 1)[1].split('};', 1)[0]
    fens = re.findall(r'"([^"\n]+)"', text)
    engines = [Engine(path.resolve(), path.resolve().parent) for path in (args.baseline, args.engine)]
    def search(engine, fen, rule=None):
        if rule:
            engine.send('setoption name Repetition Rule value ' + rule)
        engine.send('ucinewgame')
        engine.ready()
        engine.send('position fen ' + fen)
        engine.send('go depth 10')
        _, lines = engine.until('bestmove')
        info = [line for line in lines if line.startswith('info depth ')][-1]
        return (lines[-1], tuple(re.findall(r'(?:depth|seldepth|nodes|score cp|score mate) -?\d+', info)),
                info.split(' pv ', 1)[-1])
    try:
        for engine in engines:
            engine.send('uci')
            _, identity = engine.until('uciok')
            if engine is engines[1]:
                option = [s for s in identity if s.startswith('option name Repetition Rule ')][0]
                assert 'default ComputerRule' in option and 'var SkyRule' in option and 'var AsianRule' in option, option
            for command in ('Threads value 1', 'Hash value 16', 'Ponder value false',
                            'EvalFile value ' + str(args.network.resolve())):
                engine.send('setoption name ' + command)
            engine.ready()
        for fen in fens:
            assert search(engines[0], fen) == search(engines[1], fen), fen
        # A live rule switch must stop the old search, finish it, and remain responsive.
        engine = engines[1]
        engine.send('position startpos')
        engine.send('go infinite')
        engine.send('setoption name Repetition Rule value SkyRule')
        engine.until('bestmove')
        engine.ready()
        engine.send('setoption name Threads value 4')
        engine.ready()
        mixed = '4k4/R8/9/n8/4P4/9/9/9/9/4K4 w - - 0 1'
        for rule in ('SkyRule', 'AsianRule', 'ComputerRule', 'AsianRule', 'SkyRule'):
            engine.send('setoption name Repetition Rule value ' + rule)
            engine.send('ucinewgame')
            engine.ready()
            engine.send('position fen ' + mixed + ' moves a8e8 e9d9 e8a8')
            engine.send('go depth 6 searchmoves d9e9')
            _, lines = engine.until('bestmove')
            assert lines[-1].startswith('bestmove d9e9'), lines
        engine.send('setoption name Threads value 1')
        engine.ready()
        # Switching back must reproduce a fresh default search, with no stale Sky TT/history.
        assert search(engines[0], fens[0]) == search(engine, fens[0], 'ComputerRule')
        result = {'passed': True, 'default_equivalent_positions': len(fens),
          'live_switch': True, 'four_thread_history_search': True, 'switch_back_equivalent': True,
          'engine_sha256': sha256(args.engine), 'baseline_sha256': sha256(args.baseline),
          'network_sha256': sha256(args.network)}
        args.output.write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result))
    finally:
        for engine in engines:
            engine.close()


if __name__ == '__main__':
    main()
