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

SkyChaseMap Position::sky_chased(Color c) {
    SkyChaseMap chase;
    Bitboard checkUs = st->checkersBB;
    Bitboard checkThem = checkers_to(sideToMove, king_square(~sideToMove));
    if (c != sideToMove)
        std::swap(checkUs, checkThem);
    std::swap(c, sideToMove);

    Bitboard attackers = pieces(sideToMove) ^ pieces(sideToMove, KING, PAWN);
    while (attackers)
    {
        Square    from = pop_lsb(attackers);
        int       attackerId = idBoard[from];
        PieceType attackerType = type_of(piece_on(from));
        Bitboard  attacks = attacks_bb(attackerType, from, pieces());

        if (blockers_for_king(sideToMove) & from)
            attacks &= pinners(~sideToMove) & ~pieces(KING);
        else
            attacks &= (pieces(~sideToMove) ^ pieces(~sideToMove, KING, PAWN))
                     | (pieces(~sideToMove, PAWN) & HalfBB[sideToMove]);

        while (attacks)
        {
            Square to = pop_lsb(attacks);
            Move   m(from, to);
            if (!sky_chase_legal(m, checkUs))
                continue;

            const PieceType victimType = type_of(piece_on(to));
            if (((attackerType == KNIGHT || attackerType == CANNON) && victimType == ROOK)
                || ((attackerType == ADVISOR || attackerType == BISHOP)
                    && (victimType == ROOK || victimType == KNIGHT || victimType == CANNON)))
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

// Walk backwards on the worker's board. rule_judge restores the board and
// state pointer afterwards. The history ring stays read-only.
Value Position::detect_sky_cycle(int d, int ply) {
    assert(d >= 4 && d <= st->repWindow && d % 2 == 0);
    const Color currentSide = sideToMove;
    const Color AColor = ~currentSide;
    const Color BColor = currentSide;
    constexpr int HistoryLimit = 128;
    constexpr int MultiChaserMoves = 6;
    const int deepSize = std::min<int>(st->repWindow, HistoryLimit);
    int ids[COLOR_NB] = {};
    for (Square s = SQ_A0; s <= SQ_I9; ++s)
        if (board[s] != NO_PIECE)
            idBoard[s] = ids[color_of(board[s])]++;

    std::array<SkyMoveInfo, MAX_HIST> info;
    int collected = 0;
    const auto collect = [&](int depth) {
        while (collected < depth)
        {
            assert(st->move.is_ok() && st->capturedPiece == NO_PIECE);
            SkyMoveInfo& moveInfo = info[collected];
            moveInfo.movedType = type_of(piece_on(st->move.to_sq()));
            const Color mover = ~sideToMove;
            const bool check = bool(st->checkersBB);
            SkyChaseMap after;
            if (check)
            {
                moveInfo.victims = 0xFFFF;
                Bitboard checks = st->checkersBB;
                while (checks)
                    moveInfo.checkers |= u16(1u << idBoard[pop_lsb(checks)]);
            }
            else
                after = sky_chased(mover);
            undo_move(st->move, NO_PIECE);
            ++collected;
            st = &stateInfos[(stateIdx - collected) & (MAX_HIST - 1)];
            if (!check)
            {
                SkyChaseMap exact = after.exact_diff(sky_chased(mover));
                moveInfo.victims = exact.victims();
                moveInfo.chasers = exact.chasers();
            }
        }
    };
    collect(d);
    const auto checked = [](const SkyMoveInfo& x) { return x.checkers != 0; };
    const auto loss_for = [&](Color offender) {
        return offender == currentSide ? mated_in(ply) : mate_in(ply);
    };
    const auto& s0 = info[0];
    const auto& s1 = info[1];
    const auto& s2 = info[2];
    const auto& s3 = info[3];
    u16 A = s0.victims & s2.victims;
    u16 B = s1.victims & s3.victims;
    const bool splitA = s0.victims && s2.victims && A == 0;
    const bool splitB = s1.victims && s3.victims && B == 0;
    const bool checkIdleA = (checked(s0) && s2.victims == 0)
                         || (checked(s2) && s0.victims == 0);
    const bool checkIdleB = (checked(s1) && s3.victims == 0)
                         || (checked(s3) && s1.victims == 0);
    const bool mixedA = A && (checked(s0) != checked(s2));
    const bool mixedB = B && (checked(s1) != checked(s3));
    const bool differentA = mixedA
      && ((s2.chasers & u16(~s0.checkers)) || (s0.chasers & u16(~s2.checkers)));
    const bool differentB = mixedB
      && ((s3.chasers & u16(~s1.checkers)) || (s1.chasers & u16(~s3.checkers)));
    for (int i = 4; i < d; i += 2)
    {
        A &= info[i].victims;
        B &= info[i + 1].victims;
    }

    if (!A && !B)
    {
        if (splitA && checkIdleB && s0.movedType != KING)
            return loss_for(AColor);
        if (splitB && checkIdleA && s1.movedType != KING)
            return loss_for(BColor);
        return VALUE_DRAW;
    }
    if (A && !B)
        return loss_for(AColor);
    if (!A && B)
        return loss_for(BColor);
    if (mixedA && !mixedB && differentA)
        return loss_for(BColor);
    if (!mixedA && mixedB && differentB)
        return loss_for(AColor);

    if (mixedA != mixedB)
    {
        collect(deepSize);
        const Color mixedColor = mixedA ? AColor : BColor;
        const Color pureColor = mixedA ? BColor : AColor;
        const int parity = mixedA ? 0 : 1;
        const u16 common = mixedA ? A : B;
        int count = 0;
        u16 identities = 0;
        bool oldestWasCheck = false;
        for (int i = parity; i < deepSize; i += 2)
        {
            const auto& x = info[i];
            if (checked(x))
            {
                identities |= x.checkers;
                oldestWasCheck = true;
            }
            else if (x.victims & common)
            {
                identities |= x.chasers;
                oldestWasCheck = false;
            }
            else
                break;
            ++count;
        }
        if (count >= MultiChaserMoves && (identities & u16(identities - 1)))
            return loss_for(pureColor);
        return loss_for(oldestWasCheck ? mixedColor : pureColor);
    }
    if (mixedA && mixedB)
    {
        const bool phaseB = (checked(s1) && s0.chasers) || (checked(s3) && s2.chasers);
        return loss_for(phaseB ? BColor : AColor);
    }

    const auto extended_multi = [&](Color side, u16 commonVictims) {
        collect(deepSize);
        int count = 0;
        u16 identities = 0;
        for (int i = side == AColor ? 0 : 1; i < deepSize; i += 2)
        {
            const auto& x = info[i];
            if (checked(x))
                identities |= x.checkers;
            else
            {
                if (!(x.victims & commonVictims))
                    break;
                identities |= x.chasers;
            }
            ++count;
            if (count >= MultiChaserMoves && (identities & u16(identities - 1)))
                return true;
        }
        return false;
    };
    const bool multiA = extended_multi(AColor, A);
    const bool multiB = extended_multi(BColor, B);
    if (multiA != multiB)
        return loss_for(multiA ? BColor : AColor);
    return VALUE_DRAW;
}

}  // namespace Stockfish
