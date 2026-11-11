#!/usr/bin/env python3
"""Paired Xiangqi matches with a standalone Pikafish rule arbiter; JSONL audit log."""
import argparse
import concurrent.futures
import queue
import json
import math
import platform
import random
import statistics
import subprocess
import threading
import time
from pathlib import Path
from ultrafast_probe import Engine, sha256

START = 'rnbakabnr/9/1c5c1/p1p1p1p1p/9/9/P1P1P1P1P/1C5C1/9/RNBAKABNR w - - 0 1'
ROOT = Path(__file__).resolve().parents[1]

class Arbiter:
    def __init__(self, binary, rule='ComputerRule'):
        self.engine = Engine(binary, ROOT)
        if rule != 'ComputerRule':
            self.query('rule ' + rule)
    def query(self, command):
        self.engine.send(command)
        _, lines = self.engine.until('state ')
        prefix, moves = lines[-1].split('|')
        _, side, result, ruled, fen = prefix.strip().split(' ', 4)
        return {'side': side, 'result': int(result), 'ruled': bool(int(ruled)),
                'fen': fen, 'legal': moves.split()}
    def close(self): self.engine.close()

def configure(binary, network, options):
    engine = Engine(binary, ROOT / 'src')
    engine.send('uci')
    _, identity = engine.until('uciok')
    known = {line.split(' type ')[0][12:] for line in identity if line.startswith('option name ')}
    for name, value in options.items():
        if name == 'Repetition Rule':
            declaration = next((line for line in identity if line.startswith('option name Repetition Rule type combo ')), '')
            allowed = declaration.split(' var ')[1:]
            if type(value) is not str or value not in allowed:
                engine.close()
                raise ValueError('Invalid repetition rule: ' + str(value))
            continue
        declaration = next((line.split() for line in identity if line.startswith('option name ' + name + ' type spin ')), None)
        if not name.startswith('UF') or declaration is None:
            engine.close()
            raise ValueError('Only advertised UF spin parameters or Repetition Rule may vary: ' + name)
        if type(value) is not int or not int(declaration[declaration.index('min') + 1]) <= value <= int(declaration[declaration.index('max') + 1]):
            engine.close()
            raise ValueError('Invalid value for ' + name)
    configuration = {'Threads': 1, 'Hash': 16, 'MultiPV': 1, 'Ponder': 'false',
                     'nodestime': 0, 'EvalFile': str(network), **options}
    for name, value in configuration.items():
        if name not in known:
            engine.close()
            raise ValueError('Unknown UCI option ' + name)
        engine.send(f'setoption name {name} value {value}')
    engine.ready()
    engine.send('position startpos')
    engine.send('go depth 5')
    engine.until('bestmove ')
    engine.identity, engine.configuration = identity, configuration
    return engine

def position(fen, moves):
    return 'position fen ' + fen + (' moves ' + ' '.join(moves) if moves else '')

def analyze(engine, fen, moves, limit):
    engine.send(position(fen, moves))
    engine.ready()
    started = time.perf_counter_ns()
    engine.send('go ' + limit)
    ended, output = engine.until('bestmove ', timeout=30)
    return output[-1].split()[1], (ended - started) / 1e6, output

def generate(args):
    rng = random.Random(args.seed)
    teacher = configure(args.baseline, args.network, {})
    arbiter = Arbiter(args.arbiter, args.arbiter_rule) if getattr(args, 'arbiter_rule', 'ComputerRule') != 'ComputerRule' else Arbiter(args.arbiter)
    openings, seen = [], set()
    book_positions = []
    if args.book:
        unique = {}
        for line in args.book.read_text().splitlines():
            fields = line.split()
            if fields and not line.startswith('#'):
                unique.setdefault(' '.join(fields[:2]), ' '.join(fields[:4]) + ' 0 1')
        book_positions = list(unique.values())
        rng.shuffle(book_positions)
    try:
        teacher.send('setoption name MultiPV value 6')
        while len(openings) < args.generate:
            teacher.send('ucinewgame')
            teacher.ready()
            if args.book:
                if not book_positions: raise ValueError('Not enough balanced unique book positions')
                fen = book_positions.pop()
                state = arbiter.query('reset ' + fen)
                moves = []
            else:
                fen = START
                state = arbiter.query('reset ' + fen)
                moves = []
                for _ in range(rng.randrange(8, 25)):
                    _, _, output = analyze(teacher, fen, moves, 'depth 6')
                    choices = {}
                    for line in output:
                        fields = line.split()
                        if line.startswith('info depth ') and 'pv' in fields and 'score' in fields and 'cp' in fields:
                            if 'lowerbound' in fields or 'upperbound' in fields: continue
                            score = int(fields[fields.index('cp') + 1])
                            move = fields[fields.index('pv') + 1]
                            choices[move] = score
                    if not choices: break
                    best = max(choices.values())
                    acceptable = [m for m, value in choices.items() if value >= best - 35 and m in state['legal']]
                    if not acceptable: break
                    move = rng.choice(acceptable)
                    moves.append(move)
                    state = arbiter.query('play ' + move)
                    if state['result'] != 2: break
            key = ' '.join(state['fen'].split()[:2])
            if (args.book or len(moves) >= 8) and state['result'] == 2 and key not in seen:
                teacher.send('setoption name MultiPV value 1')
                _, _, output = analyze(teacher, fen, moves, 'depth 10')
                reports = [l.split() for l in output if l.startswith('info depth ') and ' score cp ' in l
                           and 'bound' not in l]
                teacher.send('setoption name MultiPV value 6')
                if not reports: continue
                score = int(reports[-1][reports[-1].index('cp') + 1])
                if abs(score) > 80: continue
                openings.append({'fen': fen, 'moves': moves, 'endpoint_fen': state['fen'], 'teacher_cp': score})
                seen.add(key)
                if len(openings) % 32 == 0:
                    args.output.write_text(json.dumps({'seed': args.seed, 'openings': openings}, indent=2) + '\n')
                    print('Openings:', len(openings), flush=True)
        args.output.write_text(json.dumps({'seed': args.seed, 'teacher_sha256': sha256(args.baseline),
                                          'network_sha256': sha256(args.network),
                                          'book_sha256': sha256(args.book) if args.book else None,
                                          'balance_depth': 10, 'max_abs_cp': 80,
                                          'openings': openings}, indent=2) + '\n')
    finally:
        teacher.close()
        arbiter.close()

def play(engines, arbiter, opening, candidate_white, args):
    moves = list(opening['moves'])
    fen = opening['fen']
    for index, engine in enumerate(engines):
        try:
            engine.send('ucinewgame')
            engine.ready()
        except (TimeoutError, RuntimeError, queue.Empty, OSError) as error:
            return {'score': 0. if index == 1 else 1., 'reason': 'engine-failure',
                    'error': str(error), 'moves': moves, 'plies': 0, 'searches': []}
    state = arbiter.query('reset ' + fen)
    for move in moves: state = arbiter.query('play ' + move)
    details = []
    for ply in range(args.max_plies + 1):
        if state['result'] != 2:
            white_score = .5 if state['result'] == 0 else float((state['result'] > 0) == (state['side'] == 'w'))
            return {'score': white_score if candidate_white else 1 - white_score,
                    'reason': 'rule' if state['ruled'] else 'no-legal-moves', 'moves': moves,
                    'final_fen': state['fen'], 'plies': ply, 'searches': details}
        if ply == args.max_plies:
            # Keep truncation explicit. Results must be audited for sensitivity to this limit.
            return {'score': .5, 'reason': 'ply-limit', 'moves': moves,
                    'final_fen': state['fen'], 'plies': ply, 'searches': details}
        candidate_turn = (state['side'] == 'w') == candidate_white
        index = 1 if candidate_turn else 0
        try:
            move, elapsed, output = analyze(engines[index], fen, moves, f'movetime {args.movetime}')
        except (TimeoutError, RuntimeError, queue.Empty, OSError) as error:
            return {'score': 0. if candidate_turn else 1., 'reason': 'engine-failure',
                    'error': str(error), 'moves': moves, 'plies': ply, 'searches': details}
        report = {'candidate': candidate_turn, 'wall_ms': elapsed}
        for line in reversed(output):
            fields = line.split()
            if line.startswith('info depth ') and 'nodes' in fields:
                for name in ('time', 'nodes', 'depth', 'seldepth'):
                    if name in fields: report[name] = int(fields[fields.index(name) + 1])
                break
        details.append(report)
        if move not in state['legal']:
            return {'score': 0. if candidate_turn else 1., 'reason': 'illegal-move',
                    'illegal_move': move, 'moves': moves, 'plies': ply, 'searches': details}
        moves.append(move)
        state = arbiter.query('play ' + move)

def summary(rows):
    scores = [r['score'] for pair in rows for r in pair['games']]
    pairs = [statistics.mean(r['score'] for r in pair['games']) for pair in rows]
    n = len(pairs)
    mean = statistics.mean(scores) if scores else .5
    se = statistics.stdev(pairs) / math.sqrt(n) if n > 1 else 1.
    lo, hi = max(0., mean - 1.96 * se), min(1., mean + 1.96 * se)
    elo = lambda p: 400 * math.log10(p / (1 - p)) if 0 < p < 1 else None
    # Fixed-sample empirical Bernstein bound for independent bounded pair scores.
    # Use only at the predeclared final n; interim normal intervals are descriptive.
    variance = statistics.variance(pairs) if n > 1 else .25
    radius = math.sqrt(2 * variance * math.log(4 / .05) / max(n, 1)) + 7 * math.log(4 / .05) / (3 * max(n - 1, 1))
    unresolved = sum(g['reason'] == 'ply-limit' for row in rows for g in row['games'])
    reasons = {}
    timing = {}
    for pair in rows:
        for game in pair['games']:
            reasons[game['reason']] = reasons.get(game['reason'], 0) + 1
    for candidate in (False, True):
        searches = [s for row in rows for g in row['games'] for s in g['searches'] if s['candidate'] == candidate]
        metrics = {}
        for key in ('wall_ms', 'time', 'nodes', 'depth'):
            values = [s[key] for s in searches if key in s]
            if values:
                ordered = sorted(values)
                metrics[key] = {'median': statistics.median(values), 'mean': statistics.mean(values),
                                'p95': ordered[math.ceil(.95 * len(ordered)) - 1], 'max': max(values)}
        timing['candidate' if candidate else 'baseline'] = metrics
    return {'pairs': n, 'games': len(scores), 'wins': scores.count(1.), 'draws': scores.count(.5),
            'losses': scores.count(0.), 'score': mean, 'elo': elo(mean),
            'descriptive_pair_95pct': [lo, hi], 'descriptive_elo_95pct': [elo(lo), elo(hi)],
            'fixed_n_empirical_bernstein_95pct': [max(0., mean - radius), min(1., mean + radius)],
            'unresolved_games': unresolved,
            'unresolved_score_bounds': [mean - .5 * unresolved / max(len(scores), 1), mean + .5 * unresolved / max(len(scores), 1)],
            'timing': timing, 'reasons': reasons}

def matches(args):
    opening_data = json.loads(args.openings.read_text())
    openings = opening_data['openings'] if isinstance(opening_data, dict) else opening_data
    openings = openings[args.opening_offset:args.opening_offset + args.opening_count]
    if args.pairs > len(openings): raise ValueError('Need a unique opening for every pair')
    options = json.loads(args.options)
    baseline_options = json.loads(getattr(args, 'baseline_options', '{}'))
    keys = [' '.join(o.get('endpoint_fen', o['fen']).split()[:2]) + (' '.join(o['moves']) if 'endpoint_fen' not in o else '') for o in openings]
    if len(keys) != len(set(keys)): raise ValueError('Opening bank contains duplicates')
    identities = []
    baseline_network = getattr(args, 'baseline_network', None) or args.network
    for binary, network, values in ((args.baseline, baseline_network, baseline_options),
                                    (args.candidate, args.network, options)):
        engine = configure(binary, network, values)
        identities.append({'identity': engine.identity, 'configuration': engine.configuration})
        engine.close()
    rng = random.Random(args.seed)
    order = list(range(len(openings)))
    rng.shuffle(order)
    jobs = [(i, opening_index, bool(rng.getrandbits(1))) for i, opening_index in enumerate(order[:args.pairs])]
    metadata = {'baseline': str(args.baseline), 'candidate': str(args.candidate), 'options': options,
                'baseline_sha256': sha256(args.baseline), 'candidate_sha256': sha256(args.candidate),
                'network_sha256': sha256(args.network), 'arbiter_sha256': sha256(args.arbiter),
                'openings_sha256': sha256(args.openings), 'movetime_ms': args.movetime,
                'workers': args.workers, 'seed': args.seed, 'planned_pairs': args.pairs,
                'max_plies': args.max_plies, 'platform': platform.platform(),
                'timing_policy': 'go movetime; actual wall time retained, 30s process-failure timeout; no GUI flag-fall adjudication',
                'statistics': 'fixed sample size; paired scores; normal CI descriptive, Bernstein fixed-n only; interim results do not justify stopping'}
    metadata['baseline_options'] = baseline_options
    metadata['baseline_network'] = str(baseline_network)
    metadata['baseline_network_sha256'] = sha256(baseline_network)
    metadata['candidate_network'] = str(args.network)
    metadata['opening_offset'], metadata['opening_count'] = args.opening_offset, args.opening_count
    metadata['engines'] = identities
    metadata['initialization'] = 'Each EPD starts a new game with rule60=0; complete history preserved only from that FEN onward'
    metadata['arbiter_rule'] = getattr(args, 'arbiter_rule', 'ComputerRule')
    metadata['openings'] = str(args.openings)
    metadata['adjudication'] = 'Pikafish repetition/check/chase/rule60 and no-legal-moves; material draw shortcuts disabled'
    metadata['runner_sha256'] = sha256(Path(__file__).resolve())
    metadata['source_diff'] = subprocess.check_output(['git', 'diff'], cwd=ROOT, text=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({'metadata': metadata}) + '\n')
    lock = threading.Lock()
    rows = []
    def worker(chunk):
        engines, arbiter = [], None
        try:
            engines = [configure(args.baseline, baseline_network, baseline_options), configure(args.candidate, args.network, options)]
            arbiter = Arbiter(args.arbiter, args.arbiter_rule) if getattr(args, 'arbiter_rule', 'ComputerRule') != 'ComputerRule' else Arbiter(args.arbiter)
            for pair_index, opening_index, first_white in chunk:
                games = []
                for color in (first_white, not first_white):
                    game = play(engines, arbiter, openings[opening_index], color, args)
                    games.append(game)
                    if game['reason'] in ('engine-failure', 'illegal-move'):
                        for engine in engines:
                            if engine.process.poll() is None: engine.process.kill()
                            engine.process.wait()
                            engine.close()
                        engines = [configure(args.baseline, baseline_network, baseline_options), configure(args.candidate, args.network, options)]
                row = {'pair_index': pair_index, 'opening_index': opening_index,
                       'candidate_white_first': first_white, 'games': games}
                with lock:
                    rows.append(row)
                    with args.output.open('a') as stream: stream.write(json.dumps(row) + '\n')
                    if len(rows) % 16 == 0: print(json.dumps(summary(rows)), flush=True)
        finally:
            for engine in engines: engine.close()
            if arbiter: arbiter.close()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(worker, jobs[index::args.workers]) for index in range(args.workers)]
        for future in futures: future.result()
    result = {'metadata': metadata, 'summary': summary(rows)}
    args.output.with_suffix('.summary.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2), flush=True)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--baseline', type=Path, required=True)
    p.add_argument('--candidate', type=Path)
    p.add_argument('--network', type=Path, required=True)
    p.add_argument('--baseline-network', type=Path, help='Baseline-specific compatible NNUE; defaults to --network')
    p.add_argument('--arbiter', type=Path, required=True)
    p.add_argument('--arbiter-rule', choices=['ComputerRule', 'SkyRule', 'AsianRule'], default='ComputerRule')
    p.add_argument('--openings', type=Path)
    p.add_argument('--opening-offset', type=int, default=0)
    p.add_argument('--opening-count', type=int, default=1000000)
    p.add_argument('--options', default='{}')
    p.add_argument('--baseline-options', default='{}')
    p.add_argument('--movetime', type=int, default=20)
    p.add_argument('--pairs', type=int, default=128)
    p.add_argument('--workers', type=int, default=4)
    p.add_argument('--max-plies', type=int, default=600)
    p.add_argument('--seed', type=int, default=20261111)
    p.add_argument('--book', type=Path, help='Import shuffled, deduplicated and balance-filtered EPD positions')
    p.add_argument('--generate', type=int, help='Generate this many diverse balanced openings instead of playing matches')
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    for name in ('baseline', 'candidate', 'network', 'baseline_network', 'arbiter', 'openings', 'output'):
        value = getattr(args, name)
        if value: setattr(args, name, value.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.generate: generate(args)
    else:
        if not args.candidate or not args.openings: p.error('Matches require --candidate and --openings')
        matches(args)
if __name__ == '__main__': main()
