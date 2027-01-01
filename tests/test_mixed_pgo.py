#!/usr/bin/env python3
"""Exercise mixed PGO over real pipes without a compiler, engine or NNUE."""

import contextlib
import io
from pathlib import Path
import queue
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import mixed_pgo as pgo


def engine(fault):
    """Minimal synchronous UCI peer. A miss replaces the pending ponder."""
    pending = None
    pv = 1
    for line in sys.stdin:
        cmd = line.strip()
        if pending and not cmd.startswith(('ponderhit', 'wbponderhit', 'stop', 'wbmiss ')):
            sys.exit(f'Unexpected command during ponder: {cmd}')
        if cmd == 'uci':
            if fault != 'no_atomic':
                print('option name WB_AtomicMissV1 type check default false')
            if fault != 'unsupported':
                print('option name WB_DualPonderV1 type check default false')
            print('uciok')
        elif cmd == 'isready':
            print('readyok')
        elif cmd == 'bench':
            print('bestmove b2b9')
            if fault == 'eof':
                return
            print('Nodes searched  : 1234', file=sys.stderr)
            print('Nodes/second    : 123', file=sys.stderr)
        elif cmd.startswith('setoption name MultiPV'):
            pv = int(cmd.split()[-1])
        elif cmd.startswith('setoption name nodestime') and fault == 'option':
            print('No such option: nodestime')
        elif cmd.startswith(('go ', 'wbponder ', 'wbsingle ', 'wbmiss ')):
            if cmd.startswith('wbmiss '):
                if cmd.split()[2] != pending or fault == 'miss_rejected':
                    print(f'info string wbmiss id {pending} rejected inactive')
                    continue
                if fault == 'leaked_move':
                    print('bestmove a9b9')
                print(f'info string wbmiss id {pending} ready')
                pending = None
                if fault == 'no_restart':
                    print('bestmove b9c7')
                    continue
            elif cmd.startswith('wbsingle '):
                pending = cmd.split()[2]
                seq = '0' if fault == 'wrong_id' else pending
                print(f'info string wbsingle id {seq} ready')
            elif cmd.startswith('wbponder '):
                pending = cmd.split()[2]
                if fault == 'rejected':
                    print(f'info string wbponder id {pending} rejected busy')
                    continue
                print(f'info string wbponder id {pending} ready primary 3 secondary 1')
            elif cmd.startswith('go ponder'):
                pending = 'ordinary'
            depth = cmd.split()[2] if cmd.startswith('go depth') else 6
            if fault != 'multipv' or pv == 1:
                print(f'info depth {depth} seldepth 9 multipv {pv} score cp 1 nodes 123 pv b2b9')
            if not pending:
                move = 'b2b9'
                if 'searchmoves' in cmd:
                    move = cmd.split()[-1] if fault != 'chase' else 'g6g3'
                print('bestmove', move)
        elif pending:
            if cmd.endswith('branch 2') and fault != 'selection':
                print(f'info string wbponder id {pending} selected branch 2')
            print('bestmove a9b9 ponder b2b9')
            pending = None
        elif cmd == 'quit':
            if fault == 'profile':
                print('libgcov profiling error: cannot open file', file=sys.stderr)
            sys.exit(7 if fault == 'exit' else 0)
    sys.exit('Driver closed stdin without quit')


class MixedPGO(unittest.TestCase):
    def run_driver(self, fault='ok'):
        with contextlib.redirect_stdout(io.StringIO()) as log:
            pgo.train([sys.executable, '-u', __file__, '--engine', fault])
        return log.getvalue().splitlines()

    def test_deterministic_workload(self):
        transcript = self.run_driver()
        self.assertEqual(transcript, self.run_driver())
        self.assertEqual(transcript.count('> bench'), 1)
        for cmd in ('go depth 12', 'go nodes 250000', 'setoption name MultiPV value 3',
                    'go wtime 4000 btime 4000 winc 50 binc 50', 'go movetime 150', 'quit'):
            self.assertIn('> ' + cmd, transcript)
        prefixes = ('> setoption name nodestime', '> setoption name WB_', '> go ponder',
                    '> ponderhit', '> wb', '> stop')
        self.assertEqual([line for line in transcript if line.startswith(prefixes)], [
            '> setoption name nodestime value 1000', '> setoption name nodestime value 0',
            '> go ponder movetime 100', '> ponderhit',
            '> setoption name WB_DualPonderV1 value true', '> setoption name WB_AtomicMissV1 value true',
            '> wbponder id 1 primary b2b9 secondary h2h9 movetime 75', '> wbponderhit id 1 branch 1',
            '> wbponder id 2 primary b2b9 secondary h2h9 movetime 75', '> wbponderhit id 2 branch 2',
            '> wbponder id 3 primary b2b9 secondary h2h9 movetime 75', '> stop',
            '> wbsingle id 4 primary b2b9 go movetime 75', '> ponderhit',
            '> wbsingle id 5 primary b2b9 go movetime 75', '> wbmiss id 5 actual h2e2 go depth 6',
            '> wbponder id 6 primary b2b9 secondary h2h9 movetime 75', '> wbmiss id 6 actual h2e2 go depth 6',
        ])
        self.assertEqual(sum(' searchmoves ' in line for line in transcript), 2)
        self.assertEqual(sum(line.startswith('> position fen ') and ' moves ' in line
                             for line in transcript), 4)
        self.assertEqual(transcript[-1], 'Mixed PGO training complete')

    def test_errors_are_fatal(self):
        for fault, message in [('unsupported', 'uciok'), ('eof', 'EOF'), ('option', 'No such option'),
                               ('multipv', 'bestmove'), ('chase', 'g6g3'), ('rejected', 'rejected'),
                               ('no_atomic', 'uciok'), ('wrong_id', 'wbsingle id 0'),
                               ('miss_rejected', 'rejected'), ('leaked_move', 'bestmove'),
                               ('no_restart', 'bestmove'), ('selection', 'bestmove'),
                               ('profile', 'profiling error'), ('exit', 'code 7')]:
            with self.subTest(fault=fault), self.assertRaisesRegex(RuntimeError, message):
                self.run_driver(fault)

    def test_timeout(self):
        uci = pgo.UCI.__new__(pgo.UCI)
        uci.lines = queue.Queue()
        with self.assertRaisesRegex(TimeoutError, 'readyok'):
            uci.until('readyok', timeout=0.01)


if __name__ == '__main__':
    if sys.argv[1:2] == ['--engine']:
        engine(sys.argv[2])
    else:
        unittest.main()
