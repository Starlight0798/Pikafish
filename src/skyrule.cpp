/*
  SkyRule repetition classification. Distributed under the GNU GPL, version 3
  or later; see Copying.txt. Adapted from apolloae/Pikafish-SkyRule-Lab,
  commit 17b739a4a529e0c2646fb337ebf163611e64edfa (GPL-3.0).
  https://github.com/apolloae/Pikafish-SkyRule-Lab
  Local changes isolate history, preserve piece identities, and record moved types.
*/

#include "position.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstring>

#include "movegen.h"

namespace Stockfish {

using namespace Attacks;

// A relation used as the before/after baseline ignores checkers already present.
// Otherwise merely blocking a check would manufacture unrelated new chases.
bool Position::sky_chase_legal(Move m, Bitboard existingCheckers) const {
    assert(m.is_ok());
    const Color us = sideToMove;
    const Square from = m.from_sq(), to = m.to_sq();
    const Bitboard occupied = (pieces() ^ from) | to;
    assert(color_of(moved_piece(m)) == us);
    if (type_of(piece_on(from)) == KING)
        return !(checkers_to(~us, to, occupied) & ~existingCheckers);
    return !(checkers_to(~us, king_square(us), occupied) & ~square_bb(to)
             & ~existingCheckers);
}

SkyChaseMap Position::sky_chased(Color c, Bitboard exclude) {
    ensure_check_info();
    SkyChaseMap chase;
    // When the king moves, an existing line of attack freed only by
    // unpinning its attacker is not a new chase (3eb43a6c). Ignore pins
    // only in this before-map, never for actual captures or recaptures.
    const bool kingBaseline = bool(exclude & pieces(c, KING));
    Bitboard checkUs = st->checkersBB;
    Bitboard checkThem = checkers_to(sideToMove, king_square(~sideToMove));
    if (c != sideToMove)
        std::swap(checkUs, checkThem);
    std::swap(c, sideToMove);

    // Only stationary attackers carry their old relations into the baseline.
    // The mover can chase the same victim from a new square on the same line.
    Bitboard attackers = pieces(sideToMove) & ~(pieces(sideToMove, KING, PAWN) | exclude);
    while (attackers)
    {
        Square    from = pop_lsb(attackers);
        int       attackerId = idBoard[from];
        PieceType attackerType = type_of(piece_on(from));
        Bitboard  attacks = attacks_bb(attackerType, from, pieces());

        if (!kingBaseline && (blockers_for_king(sideToMove) & from))
            attacks &= pinners(~sideToMove) & ~pieces(KING);
        else
            attacks &= (pieces(~sideToMove) ^ pieces(~sideToMove, KING, PAWN))
                     | (pieces(~sideToMove, PAWN) & HalfBB[sideToMove]);

        while (attacks)
        {
            Square to = pop_lsb(attacks);
            Move   m(from, to);
            if (!kingBaseline && !sky_chase_legal(m, checkUs))
                continue;

            const PieceType victimType = type_of(piece_on(to));
            // Only a rook can be chased regardless of a legal recapture.
            if (victimType == ROOK && attackerType != ROOK)
            {
                chase.add(idBoard[to], attackerId);
                continue;
            }

            bool trueChase = true;
            int id;
            const Piece captured = do_move(m, id);
            Bitboard recaptures = attackers_to(to) & pieces(sideToMove);
            while (recaptures)
                if (sky_chase_legal(Move(pop_lsb(recaptures), to), checkThem))
                {
                    trueChase = false;
                    break;
                }
            undo_move(m, captured, id);
            if (!trueChase)
                continue;

            if (attackerType == victimType)
            {
                sideToMove = ~sideToMove;
                if ((attackerType == KNIGHT && ((between_bb(from, to) ^ to) & pieces()))
                    || !sky_chase_legal(Move(to, from), checkThem))
                    chase.add(idBoard[to], attackerId);
                sideToMove = ~sideToMove;
            }
            else
                chase.add(idBoard[to], attackerId);
        }
    }
    std::swap(c, sideToMove);
    return chase;
}

void Position::sky_init_ids() {
    int ids[COLOR_NB] = {};
    for (Color c : {WHITE, BLACK})
    {
        Bitboard occupied = pieces(c);
        while (occupied)
            idBoard[pop_lsb(occupied)] = ids[c]++;
    }
}

// Test a pass by the defender, then exactly one legal checking move. Use
// private scratch states: the board may be rewound, so do_move/null_move
// would overwrite actual history. Neither NNUE nor search is involved.
bool Position::sky_mate_threat() {
    assert(!checkers());
    const Color attacker = ~sideToMove;
    if (!pieces(attacker, ROOK, CANNON, KNIGHT, PAWN))
        return false;
    StateInfo* original = st;
    StateInfo pass, reply;
    st = &pass;
    sideToMove = attacker;
    st->checkersBB = 0;
    clear_extra_bitboards();
    bool mate = false;
    for (Move m : MoveList<ALL>(*this))
    {
        if (!gives_check(m))
            continue;
        const Piece taken = piece_on(m.to_sq());
        if (taken)
            remove_piece(m.to_sq());
        move_piece(m.from_sq(), m.to_sq());
        sideToMove = ~attacker;
        st = &reply;
        st->checkersBB = checkers_to(attacker, king_square(sideToMove));
        clear_extra_bitboards();
        mate = checkers() && !MoveList<EVASIONS>(*this).size();
        move_piece(m.to_sq(), m.from_sq());
        if (taken)
            put_piece(taken, m.to_sq());
        st = &pass;
        sideToMove = attacker;
        if (mate)
            break;
    }
    sideToMove = ~attacker;
    st = original;
    return mate;
}

// Rewind one capture-free ply with stable IDs. The caller saves the board
// and restores it after the walk; only classifications persist.
SkyMove Position::sky_classify_and_rewind(StateInfo* before) {
    const Move m = st->move;
    SkyMove& kind = st->skyMove;
    const Color mover = ~sideToMove;
    if (kind == SkyMove::Unknown && sky_mate_threat())
        kind = SkyMove::Kill;
    SkyChaseMap after;
    if (kind == SkyMove::Unknown && !before->checkersBB)
        after = sky_chased(mover);
    undo_move(m, NO_PIECE);
    st = before;
    if (kind == SkyMove::Unknown)
    {
        if (checkers())
            kind = type_of(moved_piece(m)) == KING ? SkyMove::Idle : SkyMove::Evasion;
        else if (!after.victims())
            kind = SkyMove::Idle;
        else if (after.exact_diff(sky_chased(mover, square_bb(m.from_sq()))).victims())
            kind = SkyMove::Chase;
        // Restoring the pin distinguishes an unpin from a genuinely quiet
        // king move for fivefold repetition (3f805e0d, 29af7627).
        else if (type_of(moved_piece(m)) == KING && after.exact_diff(sky_chased(mover)).victims())
            kind = SkyMove::Unpin;
        else
            kind = SkyMove::Idle;
    }
    return kind;
}

// Only count quiet returns. A forcing move and its response do not count,
// otherwise a mixed 12/18-move streak can be cut short by a spurious draw.
bool Position::sky_fivefold() {
    const int window = st->repWindow;
    const auto previous = [this](int d) -> StateInfo& {
        return stateInfos[(stateIdx - d) & (MAX_HIST - 1)];
    };
    int matches = 1;
    for (int i = 4; i <= window && matches < 5; i += 2)
        if (previous(i).key == st->key && same_placement(i))
            ++matches;
    if (matches < 5)
        return false;

    std::byte saved[offsetof(Position, filter)];
    std::memcpy(saved, (const void*) this, sizeof(saved));
    sky_init_ids();
    const auto originalBoard = board;
    int quiet = 0;
    for (int d = 0; d <= window && quiet < 5; d += 2)
    {
        if (st->key == previous(0).key && board == originalBoard)
        {
            const bool idle = d == window || sky_classify_and_rewind(&previous(d + 1)) == SkyMove::Idle;
            const bool reply = d + 1 >= window || sky_classify_and_rewind(&previous(d + 2)) == SkyMove::Idle;
            if (idle && reply)
                ++quiet;
            else if (!d)
                break;
        }
        else if (d + 1 < window)
        {
            undo_move(st->move, NO_PIECE);
            st = &previous(d + 1);
            undo_move(st->move, NO_PIECE);
            st = &previous(d + 2);
        }
    }
    std::memcpy((void*) this, saved, sizeof(saved));
    st = &previous(0);
    return quiet >= 5;
}

// Scan one side's uninterrupted forcing suffix. A capture or a search null
// move bounds repWindow. IDs are anchored to this position, not past boards.
// parity 1: side to move; parity 0: the opponent who just moved.
SkyStreak Position::sky_streak(int parity) {
    const int window = st->repWindow;
    const auto previous = [this](int d) -> StateInfo& {
        return stateInfos[(stateIdx - d) & (MAX_HIST - 1)];
    };
    for (int d = parity; d < 12; d += 2)
        if (previous(d).skyMove == SkyMove::Idle)
            return {};

    std::byte saved[offsetof(Position, filter)];
    std::memcpy(saved, (const void*) this, sizeof(saved));
    sky_init_ids();
    int pure = 0, jc = 0, jk = 0;
    u16 jcMovers = 0, jkMovers = 0, checkersSeen = 0, commonCheckers = 0;
    bool pureOpen = true, jcOpen = true, jkOpen = true, chaseOnly = false;
    bool hasChase = false, hasKill = false;
    SkyMove last = SkyMove::Unknown;
    SkyStreak streak;
    for (int d = 0; d < window && (pureOpen || jcOpen || jkOpen); ++d)
    {
        const Move m = st->move;
        StateInfo* before = &previous(d + 1);
        if ((d & 1) != parity)
        {
            undo_move(m, NO_PIECE);
            st = before;
            continue;
        }
        const u16 moved = u16(1u << idBoard[m.to_sq()]);
        if (st->skyMove == SkyMove::Check && pureOpen && (!pure || last == SkyMove::Check))
        {
            // A double check advances both checkers. Intersect just the
            // newest six, even when an older check came from a third piece.
            Bitboard checks = st->checkersBB;
            u16 ids = 0;
            while (checks)
                ids |= u16(1u << idBoard[pop_lsb(checks)]);
            checkersSeen |= ids;
            if (pure < 6)
                commonCheckers = pure ? u16(commonCheckers & ids) : ids;
        }
        const SkyMove kind = sky_classify_and_rewind(before);
        if (kind == SkyMove::Idle || kind == SkyMove::Unpin || (kind == SkyMove::Kill && checkers()))
            break;
        if (kind == SkyMove::Evasion)
        {
            // A block can carry chases across it, but not older checks.
            chaseOnly = true;
            jkOpen = false;
            if (last == SkyMove::Unknown)
                last = SkyMove::Chase;
            else if (last != SkyMove::Chase)
                pureOpen = false;
            continue;
        }
        // Independent check/chase and check/kill counters (750010ac,
        // 34830620). A chase is a mover but not a check/kill turn.
        if (kind == SkyMove::Kill || (chaseOnly && kind == SkyMove::Check))
            jcOpen = false;
        if (jcOpen)
        {
            jcMovers |= moved;
            hasChase |= kind == SkyMove::Chase;
            jcOpen = ++jc < 18;
        }
        if (jkOpen)
        {
            jkMovers |= moved;
            hasKill |= kind == SkyMove::Kill;
            if (kind != SkyMove::Chase)
                jkOpen = ++jk < 18;
        }
        if (last == SkyMove::Unknown)
            last = kind;
        if (last != kind)
            pureOpen = false;
        if (pureOpen)
            pureOpen = ++pure < 18;
        if (std::max({pure, jc, jk}) + (window - d - 1) / 2 < 6)
            break;
    }
    // Trial assumptions: six pure threats; count actual moving pieces for
    // mixed runs, with the two-piece cap extended to three or more movers.
    streak.sixChecks = last == SkyMove::Check && pure >= 6;
    if (streak.sixChecks)
    {
        if (pure >= 6 * std::clamp(popcount(Bitboard(checkersSeen)), 2, 3))
            streak.pure = SkyCheck;  // Entire 12/18-check run has hit its cap.
        else if (commonCheckers)
            streak.pure = SkyLimit(SkyCheck | (u32(commonCheckers) << SkyCheckerShift));
    }
    if (last == SkyMove::Kill && pure >= 6)
        streak.pure = SkyKill;
    if (last == SkyMove::Chase && pure >= 6)
        streak.pure = SkyChase;
    // At twelve turns the proposed mover must also be the same piece.
    // Both live suffixes share their newest mover, so one ID suffices.
    const auto mixed = [](int n, u16 movers, u32 kinds) -> u32 {
        if (n >= 18)
            return kinds;
        if (n >= 12 && !(movers & (movers - 1)))
            return (kinds << SkySingleShift) | (u32(lsb(u64(movers))) << SkyMoverShift);
        return 0;
    };
    streak.mixed = SkyLimit(mixed(jc, jcMovers, SkyChase | (hasChase ? SkyCheck : SkyNone))
                          | mixed(jk, jkMovers, SkyKill | (hasKill ? SkyCheck : SkyNone)));
    std::memcpy((void*) this, saved, sizeof(saved));
    st = &stateInfos[stateIdx];
    return streak;
}

SkyLimit Position::sky_compute_limit() {
    const auto streak = sky_streak(1);
    if (streak.pure || streak.sixChecks)
    {
        const auto theirs = sky_streak(0);
        if ((streak.sixChecks && theirs.sixChecks)
            || ((streak.pure == SkyKill || streak.pure == SkyChase)
                && (theirs.pure == SkyKill || theirs.pure == SkyChase)))
            return SkyDraw;
    }
    const auto pure = (streak.mixed & SkyCheck) && (streak.pure & SkyCheck) ? SkyNone : streak.pure;
    const auto ours = SkyLimit(streak.mixed | pure);
    if (!ours)
        return SkyNone;
    // Require a deviation only if the board permits it, before applying
    // searchmoves restrictions. Never manufacture a loss by filtering.
    for (Move m : MoveList<ALL>(*this))
        if (!sky_forbidden(m, ours))
            return ours;
    return SkyNone;
}

bool Position::sky_forbidden(Move m, SkyLimit limit) {
    if (!limit || limit == SkyDraw || capture(m))
        return false;
    const bool check = gives_check(m);
    const u32 relevant = check ? u32(SkyCheck) : u32(SkyKill | SkyChase);
    const u32 single   = (limit >> SkySingleShift) & relevant;
    const Color us     = sideToMove;
    if ((!check && checkers()) || (!(limit & relevant) && !single))
        return false;
    const u16 limited = check ? u16(limit >> SkyCheckerShift) : 0;
    if (single || limited || (!check && (limit & SkyChase)))
        sky_init_ids();
    const u32 same = single && u32(idBoard[m.from_sq()]) == (limit >> SkyMoverShift) ? single : 0;
    if (!((limit | same) & relevant))
        return false;
    SkyChaseMap before;
    if (limited && !same)
        idBoard[m.to_sq()] = idBoard[m.from_sq()];
    if (!check && ((limit | same) & SkyChase))
    {
        before = sky_chased(us, square_bb(m.from_sq()));
        idBoard[m.to_sq()] = idBoard[m.from_sq()];
    }
    do_move(m);
    bool forbidden = check;
    if (limited && !same)
    {
        forbidden = false;
        Bitboard checks = checkers();
        while (checks && !forbidden)
            forbidden = limited & (1u << idBoard[pop_lsb(checks)]);
    }
    else if (!check)
        forbidden = sky_mate_threat() ? bool((limit | same) & SkyKill)
                  : ((limit | same) & SkyChase) && sky_chased(us).exact_diff(before).victims();
    if (forbidden && !MoveList<ALL>(*this).size())
        forbidden = false;  // Checkmate or stalemate wins immediately.
    undo_move(m);
    return forbidden;
}

}  // namespace Stockfish
