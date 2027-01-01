#!/usr/bin/env python3
"""Exercise WB_AtomicMissV1 against a native engine: python tests/atomic_miss.py ENGINE."""
from pathlib import Path
import re
import sys
import time

from sky_chase import CASES
from verify_release import OPENING, session


SINGLE = 'wbsingle id {} primary b2b9 go {}'
DUAL = 'wbponder id {} primary b2b9 secondary h2h9 movetime 50'
MISS = 'wbmiss id {} actual h2e2 go {}'
CLOCKS = 'wtime 2000 btime 2000 winc 10 binc 10'
PROGRESS = r'info depth [1-9]\d* .* pv \S+.*'


def verify(path):
    with session(path, {'engine_name': None}) as uci:
        send, until = uci.send, uci.until

        def expect(pattern, legal=None):
            # until rejects any intervening bestmove, including one from the
            # cancelled search while waiting for the miss acknowledgement.
            lines = until(pattern + r'|info string wb.*')
            assert re.fullmatch(pattern, lines[-1]), (pattern, lines[-1])
            for line in lines:
                move = re.search(r' (?:pv|currmove) (\S+)', line)
                if move:
                    assert legal is not None and move[1] in legal, line
            return lines

        def reject(command, legal=None):
            name, _, seq = command.split()[:3]
            send(command)
            expect(rf'info string {name} id {seq} rejected \S+.*', legal)

        def replies(position):
            send('position ' + position)
            send('go perft 1')
            lines = expect(r'Nodes searched: \d+')
            moves = {line[:4] for line in lines if re.fullmatch(r'[a-i]\d[a-i]\d: 1', line)}
            assert moves and len(moves) == int(lines[-1].split()[-1]), lines
            return moves

        def finish(legal):
            lines = expect(r'bestmove \S+(?: ponder [a-i]\d[a-i]\d)?', legal)
            assert lines[-1].split()[1] in legal, lines[-1]
            # Fence the result: a second bestmove must not be silently drained.
            send('isready')
            expect('readyok')
            return {line.split(' pv ')[1].split()[0] for line in lines if ' pv ' in line}

        def single(seq, limits):
            send('position startpos')
            send(SINGLE.format(seq, limits))
            expect(f'info string wbsingle id {seq} ready', primary)

        def dual(seq):
            send('position startpos')
            send(DUAL.format(seq))
            expect(f'info string wbponder id {seq} ready primary 3 secondary 1')

        def miss(seq, limits):
            send(MISS.format(seq, limits))
            expect(f'info string wbmiss id {seq} ready', primary)

        send('uci')
        hello = until('uciok')
        for option in ('WB_AtomicMissV1', 'WB_DualPonderV1'):
            assert f'option name {option} type check default false' in hello
        send('setoption name Threads value 1')
        send('setoption name Hash value 16')
        send('setoption name Ponder value true')
        send('position startpos')
        reject(SINGLE.format(1, 'movetime 50'))
        send('setoption name Ponder value false')
        send('setoption name WB_AtomicMissV1 value true')
        reject(SINGLE.format(1, 'movetime 50'))
        send('setoption name Ponder value true')
        reject(MISS.format(1, 'depth 2'))
        reject('wbsingle id 1 primary h2h0 go depth 2')
        reject('wbsingle id 1 primary b2b9 go ponder movetime 50')

        primary, secondary, actual = [replies('startpos moves ' + move)
                                      for move in ('b2b9', 'h2h9', 'h2e2')]
        assert primary != secondary and actual not in (primary, secondary)

        # A single needs neither the dual option nor a four-thread pool.
        single(1, 'movetime 50')
        expect(PROGRESS, primary)
        reject('wbmiss id 1 actual b2b9 go depth 2', primary)
        reject('wbponderhit id 1 branch 1', primary)
        miss(1, 'movetime 20')
        finish(actual)
        reject(MISS.format(1, 'depth 2'))

        send('setoption name Threads value 4')
        send('position startpos')
        reject(DUAL.format(2))
        send('setoption name WB_DualPonderV1 value true')
        send('ucinewgame')
        uci.ready()
        send('position startpos')
        reject(DUAL.format(1))  # IDs survive newgame and are shared across modes.
        reject(MISS.format(1, 'depth 2'))
        dual(2)
        expect(PROGRESS, primary)
        for seq in (0, 1, 3):
            reject(MISS.format(seq, 'depth 2'), primary)
        for bad_id in ('-1', '4294967296', 'x'):
            send(MISS.format(bad_id, 'depth 2'))
            expect(r'info string wbmiss id \d+ rejected \S+.*', primary)
        for args in ('actual b2b9 go depth 2', 'actual h2h9 go depth 2',
                     'actual h2h0 go depth 2', 'actual xxxx go depth 2',
                     'h2e2 go depth 2', 'actual h2e2 depth 2', 'actual h2e2 go'):
            reject('wbmiss id 2 ' + args, primary)
        for limits in ('movetime 0', 'depth -1', 'nodes nope', 'movetime 20 extra',
                       'depth 2 depth 3', 'infinite movetime 20', 'wtime 2000',
                       'ponder movetime 20', 'perft 1', 'depth 2 searchmoves b9c7'):
            reject(MISS.format(2, limits), primary)
        # The same pair must still be live. Once replaced, even its own ID
        # cannot redirect the foreground search a second time.
        miss(2, 'infinite')
        expect(PROGRESS, actual)
        reject(MISS.format(2, 'depth 2'), actual)
        send('stop')
        finish(actual)
        send('position startpos')
        reject(SINGLE.format(2, 'depth 2'))

        for seq, (old, new) in enumerate([('nodes 1000', CLOCKS), (CLOCKS, 'nodes 1000'),
                                          ('depth 2', 'depth 2')], 3):
            single(seq, old)
            miss(seq, new)  # Also exercise replacement immediately after ready.
            finish(actual)

        single(6, 'infinite')
        expect(PROGRESS, primary)
        send('stop')
        finish(primary)
        reject(MISS.format(6, 'depth 2'))
        for seq, branch in enumerate((1, 2, 0), 7):
            dual(seq)
            if branch == 2:
                expect(PROGRESS, primary)
                time.sleep(0.1)  # Select the secondary after the 50 ms budget.
            reject(MISS.format(seq - 1, 'depth 2'), primary)
            send(f'wbponderhit id {seq} branch {branch}' if branch else 'stop')
            if branch == 2:
                expect(f'info string wbponder id {seq} selected branch 2', primary)
            finish(secondary if branch == 2 else primary)
            reject(MISS.format(seq, 'depth 2'))

        # Many replies are legal in all three positions. Compare the entire
        # foreground root set, not just a potentially ambiguous bestmove.
        send('setoption name MultiPV value 64')
        for seq in (10, 11):
            if seq == 10:
                single(seq, 'infinite')
            else:
                dual(seq)
            miss(seq, 'depth 2')
            seen = finish(actual)
            assert seen == actual, seen ^ actual

        # The knight chase returns to the same board. Its seventh chase is
        # illegal both as a prediction and as an actual move.
        fen, history, risky, safe = CASES[1]
        root = f'fen {fen} moves {history}'
        safe_replies = replies(root + ' ' + safe)
        send('position ' + root)
        reject('wbsingle id 12 primary f3g1 go depth 2')
        send(f'wbsingle id 12 primary {safe} go depth 2')
        expect('info string wbsingle id 12 ready', safe_replies)
        reject('wbmiss id 12 actual f3g1 go depth 2', safe_replies)
        send('ponderhit')
        finish(safe_replies)

        # Reconstruct that same history by missing on the last bishop move.
        # Perft includes geometrically legal moves; SkyRule must filter them.
        geometric = replies(root)
        forbidden = set(risky.split())
        assert forbidden <= geometric
        prefix, last = root.rsplit(' ', 1)
        predicted = replies(prefix + ' g0i2')
        send('position ' + prefix)
        send('wbsingle id 13 primary g0i2 go infinite')
        expect('info string wbsingle id 13 ready', predicted)
        send(f'wbmiss id 13 actual {last} go depth 2')
        expect('info string wbmiss id 13 ready', predicted)
        seen = finish(geometric - forbidden)
        assert safe in seen, seen
        send('setoption name MultiPV value 1')

        # Each check forces a different capture. Even one misplaced PV or
        # bestmove across the ready boundary is unambiguously detectable.
        checks = 'fen 4k4/3R1R3/9/9/4P4/9/9/9/9/4K4 w - - 0 1'
        left = replies(checks + ' moves d8d9')
        right = replies(checks + ' moves f8f9')
        assert left == {'e9d9'} and right == {'e9f9'}, (left, right)
        send('position ' + checks)
        send('wbsingle id 14 primary d8d9 go infinite')
        expect('info string wbsingle id 14 ready', left)
        expect(PROGRESS, left)
        send('wbmiss id 14 actual f8f9 go depth 2')
        expect('info string wbmiss id 14 ready', left)
        finish(right)

        # FastHit: send early hits immediately; for late hits only wait past
        # the budget. No assertion depends on scheduler or engine latency.
        for seq, ms in enumerate((5, 500), 15):
            send('position startpos')
            send(f'go movetime {ms}')
            finish(OPENING)
            for late in (False, True):
                send('position startpos')
                send(f'go ponder movetime {ms}')
                if late:
                    expect(PROGRESS, OPENING)
                    time.sleep(ms / 1000 + 0.05)
                    reject(MISS.format(seq - 1, 'depth 2'), OPENING)
                send('ponderhit')
                finish(OPENING)
            single(seq, f'movetime {ms}')
            if ms == 5:
                expect(PROGRESS, primary)
                time.sleep(0.1)
                send('isready')
                expect('readyok', primary)
            send('ponderhit')
            finish(primary)
            reject(MISS.format(seq, 'depth 2'))
        print('passed atomic misses, single/dual hits, stop, SkyRule and ordinary UCI FastHit')


if __name__ == '__main__':
    verify(Path(sys.argv[1]).resolve())
