#!/usr/bin/env python3
"""Exercise WB_DualPonderV1 and ordinary UCI against the same native binary."""
from pathlib import Path
import re
import sys

from verify_release import session


PAIR = 'wbponder id {} primary b2b9 secondary h2h9 movetime 5'


def verify(path):
    with session(path, {'engine_name': None}) as uci:
        send, until = uci.send, uci.until
        send('uci')
        assert 'option name WB_DualPonderV1 type check default false' in until('uciok')
        send('setoption name Hash value 16')
        send('setoption name Ponder value true')
        send('position startpos')
        send(PAIR.format(1))
        until('info string wbponder id 1 rejected disabled')
        send('setoption name WB_DualPonderV1 value true')
        send('setoption name Threads value 4')
        for bad in ['id -1', 'id 0', 'id 4294967296', 'id 1 primary b2b9',
                    'id 1 primary b2b9 secondary h2h9 movetime 5 extra',
                    'id 1 primary b2b9 secondary h2h9 movetime 0',
                    'id 1 primary b2b9 secondary b2b9 movetime 5',
                    'id 1 primary b2b9 secondary h2h0 movetime 5']:
            send('wbponder ' + bad)
            until(r'info string wbponder id \d+ rejected .*')

        # The forbidden continuation is geometrically legal. The board alone
        # cannot detect it; the prediction must use the entire chase history.
        send('position fen 2bak4/1c1ra4/2n1b4/pRPNp2Np/9/4Pn3/P3cC2P/6r2/7R1/2BAKAB2 b - - 6 20 moves'
             + ' g2g3 h1f1 g3g6 f1h1' + ' g6g3 h1f1 g3g6 f1h1' * 2)
        for a, b, reason in [('g6g3', 'b8c8', 'primary'), ('b8c8', 'g6g3', 'secondary')]:
            send(f'wbponder id 1 primary {a} secondary {b} movetime 5')
            until('info string wbponder id 1 rejected ' + reason)

        # Obtain independent full root sets with the normal perft path.
        roots = {}
        for branch, move in enumerate(('b2b9', 'h2h9'), 1):
            send('position startpos moves ' + move)
            send('go perft 1')
            lines = until(r'Nodes searched: \d+')
            roots[branch] = {s[:4] for s in lines if s.endswith(': 1')}
            assert len(roots[branch]) == 41
        assert roots[1] != roots[2]
        seq = 0
        for n in [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 1]:
            send(f'setoption name Threads value {n}')
            send('ucinewgame')
            uci.ready()
            uci.search('startpos', n)
            uci.search('startpos', n, stop=True)
            send('go ponder movetime 5')
            until('info depth 2 .*')
            send('ponderhit')
            until('bestmove .*')
            if n < 4:
                send(PAIR.format(seq + 1))
                until(f'info string wbponder id {seq + 1} rejected threads')
                continue
            for branch in (1, 2, 0):
                seq += 1
                send('position startpos')
                send(PAIR.format(seq))
                until(f'info string wbponder id {seq} ready primary {n - n//4} secondary {n//4}')
                send('ponderhit')  # a standard hit cannot select a dual branch
                send(f'wbponderhit id {seq+1} branch 1')
                until(f'info string wbponderhit id {seq+1} rejected inactive')
                send(f'wbponderhit id {seq} branch 3')
                until(f'info string wbponderhit id {seq} rejected branch')
                if branch:
                    send(f'wbponderhit id {seq} branch {branch}')
                    if branch == 2:
                        until(f'info string wbponder id {seq} selected branch 2')
                else:
                    send('stop')
                lines = until('bestmove .*')
                assert lines[-1].split()[1] in roots[branch or 1], lines[-1]
                for line in lines:
                    pv = re.search(r' pv (\S+)', line)
                    if pv:
                        assert pv[1] in roots[branch or 1], line
                send(PAIR.format(seq))
                until(f'info string wbponder id {seq} rejected stale-id')
                uci.ready()
        print(f'passed {seq} dual searches, standard UCI, stale hits and SkyRule')


if __name__ == '__main__':
    verify(Path(sys.argv[1]).resolve())
