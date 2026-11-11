#!/usr/bin/env python3
"""Run a predeclared sequence of fixed-size parameter experiments, checkpointing each."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('plan', type=Path)
    p.add_argument('--output-dir', type=Path, required=True)
    args = p.parse_args()
    plan = json.loads(args.plan.read_text())
    args.output_dir.mkdir(parents=True, exist_ok=True)
    saved = args.output_dir / 'plan.json'
    if saved.exists() and json.loads(saved.read_text()) != plan:
        raise ValueError('Output directory already has a different plan')
    saved.write_text(json.dumps(plan, indent=2) + '\n')
    results = []
    for experiment in plan['experiments']:
        name = experiment['name']
        output = args.output_dir / (name + '.jsonl')
        summary = output.with_suffix('.summary.json')
        if summary.exists():
            result = json.loads(summary.read_text())
            if result['summary']['pairs'] != experiment['pairs']: raise ValueError('Incomplete cached experiment')
        else:
            command = [sys.executable, str(Path(__file__).with_name('ultrafast_match.py'))]
            options = {**plan['common'], **{k: v for k, v in experiment.items() if k != 'name'}, 'output': str(output)}
            for key, value in options.items():
                command.extend(['--' + key.replace('_', '-'), json.dumps(value) if key == 'options' else str(value)])
            print('START', name, flush=True)
            with (args.output_dir / (name + '.log')).open('w') as log:
                subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)
            result = json.loads(summary.read_text())
        results.append({'name': name, **result})
        (args.output_dir / 'results.json').write_text(json.dumps(results, indent=2) + '\n')
        s = result['summary']
        print('DONE', name, {key: s[key] for key in ('games', 'wins', 'draws', 'losses', 'elo', 'descriptive_elo_95pct', 'reasons')}, flush=True)

if __name__ == '__main__': main()
