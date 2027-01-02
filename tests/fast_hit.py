#!/usr/bin/env python3
"""Native integration checks for the FastHit gates and diagnostic boundaries."""
from pathlib import Path
import sys
import time

from dual_ponder import PAIR
from verify_release import OPENING, session


PREFIX = 'info string wbfasthit_v1 '


def verify(engine):
    with session(engine, {'engine_name': None}) as uci:
        send, until = uci.send, uci.until
        send('uci')
        hello = until('uciok')
        for option, default in [('Single', 'true'), ('Dual', 'true'), ('Timing', 'false')]:
            assert f'option name WB_FastHit{option} type check default {default}' in hello
        for name, value in [('Threads', 8), ('Hash', 16), ('Ponder', 'true'), ('WB_DualPonderV1', 'true')]:
            send(f'setoption name {name} value {value}')
        uci.ready()
        roots = {0: OPENING}
        for branch, move in enumerate(('b2b9', 'h2h9'), 1):
            send('position startpos moves ' + move)
            send('go perft 1')
            roots[branch] = {line[:4] for line in until(r'Nodes searched: 41') if line.endswith(': 1')}

        def check(lines, moves, *, applied=None, branch=1):
            assert lines[-1].split()[1] in moves, lines[-1]
            reports = [line for line in lines if line.startswith(PREFIX)]
            uci.ready()  # any duplicate bestmove before readyok is an error
            if applied is None:
                assert not reports, reports
                return
            assert len(reports) == 1, lines[-5:]
            tokens = reports[0][len(PREFIX):].split()
            fields = dict(zip(tokens[::2], tokens[1::2], strict=True))
            assert fields['applied'] == str(int(applied)), fields
            assert int(fields['branch']) == branch, fields
            if applied:
                assert fields['ready'] == fields['eligible'] == '1', fields
                assert int(fields['elapsed_us']) >= 5000, fields
                for key in ('join_us', 'select_us', 'finalize_us'):
                    assert int(fields[key]) >= 0, fields
            return fields

        def hit(branch, seq, applied):
            send('position startpos')
            send(PAIR.format(seq) if branch else 'go ponder movetime 5')
            if branch:
                until(f'info string wbponder id {seq} ready primary 6 secondary 2')
            lines = until('info depth [3-9] .*')
            # Only primary progress is visible before promotion. Give helpers
            # on oversubscribed CI hosts time to start their independent root.
            time.sleep(0.4 if branch == 2 else 0.05)
            if branch:
                send(f'wbponderhit id {seq} branch {branch}')
                if branch == 2:
                    boundary = until(f'info string wbponder id {seq} selected branch 2')
                    assert not any(s.startswith(PREFIX) for s in boundary)
            else:
                send('ponderhit')
            lines += until('bestmove .*')
            check(lines, roots[branch], applied=applied, branch=branch or 1)

        hit(0, 0, None)
        send('setoption name WB_FastHitTiming value true')
        hit(0, 0, True)
        hit(1, 1, True)
        hit(2, 2, True)
        send('setoption name WB_FastHitSingle value false')
        hit(0, 0, False)
        hit(2, 3, True)
        send('setoption name WB_FastHitSingle value true')
        send('setoption name WB_FastHitDual value false')
        hit(1, 4, False)
        hit(0, 0, True)
        send('setoption name WB_FastHitDual value true')

        # Hit during startup, then promote a mixed-limit search after its budget.
        send('position startpos')
        send('go ponder movetime 500')
        send('ponderhit')
        early = check(until('bestmove .*'), OPENING, applied=False)
        assert int(early['elapsed_us']) < 500000, early
        send('position startpos')
        send('go ponder movetime 5 depth 3')
        until('info depth 3 .*')
        time.sleep(0.02)
        send('ponderhit')
        mixed = check(until('bestmove .*'), OPENING, applied=False)
        assert mixed['reason'] == 'limits', mixed
        send('setoption name nodestime value 100')
        hit(0, 0, False)
        send('setoption name nodestime value 0')
        send('position startpos')
        send('wbponder id 5 primary b2b9 secondary h2h9 movetime 500')
        until('info string wbponder id 5 ready primary 6 secondary 2')
        send('wbponderhit id 5 branch 2')
        until('info string wbponder id 5 selected branch 2')
        early = check(until('bestmove .*'), roots[2], applied=False, branch=2)
        assert early['reason'] == 'early', early

        # Force an output switch: the last MultiPV set must belong entirely
        # to one completed depth of the selected root, including its bestmove.
        send('setoption name MultiPV value 4')
        send('position startpos')
        send(PAIR.format(6))
        until('info string wbponder id 6 ready primary 6 secondary 2')
        until('info depth [3-9] .* multipv 4 .*')
        time.sleep(0.4)
        send('wbponderhit id 6 branch 2')
        until('info string wbponder id 6 selected branch 2')
        lines = until('bestmove .*')
        check(lines, roots[2], applied=True, branch=2)
        pv = [line.split() for line in lines if line.startswith('info depth ') and ' pv ' in line]
        assert [row[row.index('multipv') + 1] for row in pv] == list('1234'), pv
        assert len({row[2] for row in pv}) == 1, pv
        moves = [row[row.index('pv') + 1] for row in pv]
        assert len(set(moves)) == 4 and set(moves) <= roots[2], moves
        assert moves[0] == lines[-1].split()[1], lines[-6:]
        send('setoption name MultiPV value 1')

        for seq in range(7, 15):
            send('position startpos')
            send(PAIR.format(seq) if seq % 2 else 'go ponder movetime 5')
            send('stop')
            check(until('bestmove .*'), roots[seq % 2])
        send('ucinewgame')
        uci.ready()
        uci.search('startpos', 8)
        # Checkmate and sole evasion. No completed iteration is possible on mate.
        for row, reply in [('4rr3', '(none)'), ('4r4', 'e0f0')]:
            send(f'position fen 3k5/9/9/9/9/9/9/{row}/9/4K4 w - - 0 1')
            send('go ponder movetime 5')
            lines = until('info depth .*')
            time.sleep(0.02)
            send('ponderhit')
            lines += until('bestmove .*')
            fields = check(lines, {reply}, applied=reply != '(none)')
            if reply == '(none)':
                assert fields['reason'] == 'not_ready' and fields['ready'] == '0', fields
        print('passed FastHit single, dual, timing, switches, limits, cancellation and terminal roots')


if __name__ == '__main__':
    verify(Path(sys.argv[1]).resolve())
