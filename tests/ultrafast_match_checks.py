#!/usr/bin/env python3
"""Focused regressions for match recovery and bounded paired statistics."""
import contextlib
import io
import json
import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import ultrafast_match as match
from ultrafast_probe import Engine

class MatchChecks(unittest.TestCase):
    def test_exited_engine_forfeit_survives_restart(self):
        calls = []
        networks = []
        class ReadyEngine(Engine):
            def __init__(self):
                super().__init__(Path('/usr/bin/true'), match.ROOT)
                self.process.wait()
                self.identity, self.configuration = [], {}
            def send(self, command): pass
            def ready(self): pass
        def configure(binary, network, options):
            calls.append(dict(options))
            networks.append(network)
            if len(calls) == 3:
                dead = Engine(Path('/usr/bin/false'), match.ROOT)
                dead.process.wait()
                return dead
            return ReadyEngine()
        class Arbiter:
            def __init__(self, binary): pass
            def query(self, command):
                return {'result': 0, 'side': 'w', 'legal': [], 'ruled': True, 'fen': match.START}
            def close(self): pass
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            openings = root / 'openings.json'
            openings.write_text(json.dumps([{'fen': match.START, 'moves': []}]))
            args = SimpleNamespace(openings=openings, opening_offset=0, opening_count=1,
                pairs=1, options='{"UFAspirationDelta":16}', baseline=Path('/usr/bin/true'),
                candidate=Path('/usr/bin/true'), network=Path('/usr/bin/true'), arbiter=Path('/usr/bin/true'),
                baseline_network=Path('/usr/bin/false'),
                seed=1, movetime=10, workers=1, max_plies=1, output=root / 'games.jsonl')
            with patch.object(match, 'configure', configure), patch.object(match, 'Arbiter', Arbiter), contextlib.redirect_stdout(io.StringIO()):
                match.matches(args)
            rows = [json.loads(line) for line in args.output.read_text().splitlines()]
            games = rows[1]['games']
            self.assertEqual(games[0]['reason'], 'engine-failure')
            self.assertEqual(games[0]['score'], 1.)
            self.assertEqual(games[1]['score'], .5)
            self.assertEqual(calls, [{}, {'UFAspirationDelta': 16}] * 3)
            self.assertEqual(networks, [Path('/usr/bin/false'), Path('/usr/bin/true')] * 3)
            metadata = rows[0]['metadata']
            self.assertEqual(metadata['baseline_network_sha256'], match.sha256(Path('/usr/bin/false')))
            self.assertEqual(metadata['candidate_network'], str(args.network))
            self.assertTrue(args.output.with_suffix('.summary.json').exists())

    def test_all_draw_interval_remains_nonzero(self):
        game = {'score': .5, 'reason': 'rule', 'searches': []}
        report = match.summary([{'games': [game, game]} for _ in range(128)])
        radius = 7 * math.log(4 / .05) / (3 * 127)
        self.assertAlmostEqual(report['fixed_n_empirical_bernstein_95pct'][0], .5 - radius)
        self.assertAlmostEqual(report['fixed_n_empirical_bernstein_95pct'][1], .5 + radius)

if __name__ == '__main__': unittest.main()
