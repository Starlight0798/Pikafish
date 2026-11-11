/*
  SkyRule repetition classification. Distributed under the GNU GPL, version 3
  or later; see Copying.txt. Adapted from apolloae/Pikafish-SkyRule-Lab,
  commit 17b739a4a529e0c2646fb337ebf163611e64edfa (GPL-3.0).
  https://github.com/apolloae/Pikafish-SkyRule-Lab
  Local changes isolate history, preserve piece identities, and record moved types.
*/

#include "position.h"

#include <algorithm>
#include <vector>

namespace Stockfish {

using namespace Attacks;

// A relation used as the before/after baseline ignores checkers already present.
// Otherwise merely blocking a check would manufacture unrelated new chases.
// ComputerRule retains its separate, strict chase_legal() implementation.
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
            const auto [captured, id] = do_move(m);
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

// Called exclusively on a private Position with a private, bounded state chain.
void Position::set_sky_info(int d, SkyMoveInfo* info) {

    for (int i = 0; i < d; ++i)
    {
        assert(st && st->previous && st->pliesFromNull > 0 && st->move.is_ok()
               && st->capturedPiece == NO_PIECE);
        StateInfo* cur = st;
        SkyMoveInfo& moveInfo = info[i];
        moveInfo = {};
        // The destination contains this move's piece BEFORE rolling back.
        moveInfo.movedType = type_of(piece_on(cur->move.to_sq()));
        const Color mover = ~sideToMove;
        if (cur->checkersBB)
        {
            moveInfo.victims = 0xFFFF;
            Bitboard checks = cur->checkersBB;
            while (checks)
                moveInfo.checkers |= u16(1u << idBoard[pop_lsb(checks)]);
            undo_move(cur->move, NO_PIECE, 0);
            st = cur->previous;
        }
        else
        {
            SkyChaseMap after = sky_chased(mover);
            undo_move(cur->move, NO_PIECE, 0);
            st = cur->previous;
            SkyChaseMap exact = after.exact_diff(sky_chased(mover));
            moveInfo.victims = exact.victims();
            moveInfo.chasers = exact.chasers();
        }
    }
}

Value Position::detect_sky_cycle(int d, int ply) {
    if (d < 4 || !st || count<ALL_PIECES>(WHITE) > 16 || count<ALL_PIECES>(BLACK) > 16)
        return VALUE_DRAW;

    const Color currentSide = sideToMove;
    const Color AColor = ~currentSide;
    const Color BColor = currentSide;
    const int historyDepth = std::min(st->pliesFromNull, 128);
    const int depth = std::max(d, historyDepth);

    // Copy only initialized fields needed by rollback classification. Every other
    // field is value-initialized; no pointer in this chain references live history.
    std::deque<StateInfo> states;
    const StateInfo* p = st;
    for (int i = 0; p && i <= depth; ++i)
    {
        states.emplace_back(StateInfo{});
        StateInfo& local = states.back();
        local.checkersBB = p->checkersBB;
        local.pliesFromNull = p->pliesFromNull;
        local.move = p->move;
        local.capturedPiece = p->capturedPiece;
        for (Color c : {WHITE, BLACK})
        {
            local.blockersForKing[c] = p->blockersForKing[c];
            local.pinners[c] = p->pinners[c];
        }
        if (i == depth || !p->previous || p->pliesFromNull <= 0 || !p->move.is_ok()
            || p->capturedPiece != NO_PIECE)
            break;
        p = p->previous;
    }
    const int available = int(states.size()) - 1;
    if (available < d)
        return VALUE_DRAW;
    for (int i = 0; i < available; ++i)
        states[i].previous = &states[i + 1];

    Position rollback{};
    rollback.board = board;
    rollback.byTypeBB = byTypeBB;
    rollback.byColorBB = byColorBB;
    std::copy(std::begin(pieceCount), std::end(pieceCount), std::begin(rollback.pieceCount));
    std::copy(std::begin(midEncoding), std::end(midEncoding), std::begin(rollback.midEncoding));
    rollback.st = &states.front();
    rollback.gamePly = gamePly;
    rollback.sideToMove = sideToMove;

    int ids[COLOR_NB] = {};
    std::fill(std::begin(rollback.idBoard), std::end(rollback.idBoard), 0);
    for (Square s = SQ_A0; s <= SQ_I9; ++s)
        if (board[s] != NO_PIECE)
            rollback.idBoard[s] = ids[color_of(board[s])]++;
    std::vector<SkyMoveInfo> info(available);
    rollback.set_sky_info(d, info.data());
    const int deepSize = std::min(available, historyDepth);
    bool deepReady = false;
    const auto ensure_deep_history = [&]() {
        if (!deepReady)
        {
            if (deepSize > d)
                rollback.set_sky_info(deepSize - d, info.data() + d);
            deepReady = true;
        }
    };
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
        if (i + 1 < d)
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
        ensure_deep_history();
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
        if (count >= 6 && (identities & u16(identities - 1)))
            return loss_for(pureColor);
        return loss_for(oldestWasCheck ? mixedColor : pureColor);
    }
    if (mixedA && mixedB)
    {
        const bool phaseB = (checked(s1) && s0.chasers) || (checked(s3) && s2.chasers);
        return loss_for(phaseB ? BColor : AColor);
    }

    const auto extended_multi = [&](Color side, u16 commonVictims) {
        ensure_deep_history();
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
            if (count >= 6 && (identities & u16(identities - 1)))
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

// AsianRule uses the lab's pair relations, without the Chinese-like advisor/bishop
// strength exemption. All hypothetical captures occur on the private rollback board.
SkyChaseMap Position::asian_chased(Color c) {
    SkyChaseMap chase;
    if (st->move == Move::none())
        return chase;

    Bitboard checkUs = st->checkersBB;
    Bitboard checkThem = checkers_to(sideToMove, king_square(~sideToMove));
    if (c != sideToMove)
        std::swap(checkUs, checkThem);
    std::swap(c, sideToMove);

    Bitboard attackers = pieces(sideToMove) ^ pieces(sideToMove, KING, PAWN);
    while (attackers)
    {
        Square from = pop_lsb(attackers);
        const int attackerId = idBoard[from];
        PieceType attackerType = type_of(piece_on(from));
        Bitboard attacks = attacks_bb(attackerType, from, pieces());
        if (blockers_for_king(sideToMove) & from)
            attacks &= pinners(~sideToMove) & ~pieces(KING);
        else
            attacks &= (pieces(~sideToMove) ^ pieces(~sideToMove, KING, PAWN))
                     | (pieces(~sideToMove, PAWN) & HalfBB[sideToMove]);

        while (attacks)
        {
            Square to = pop_lsb(attacks);
            Move m(from, to);
            if (!sky_chase_legal(m, checkUs))
                continue;
            const PieceType victimType = type_of(piece_on(to));
            if ((attackerType == KNIGHT || attackerType == CANNON) && victimType == ROOK)
            {
                chase.add(idBoard[to], attackerId);
                continue;
            }

            bool trueChase = true;
            const auto [captured, id] = do_move(m);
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

// Faithful ASIAN branch of lab 17b739a4 detect_chases(). Neither the original
// Position nor any original StateInfo is changed; only required fields are copied.
Value Position::detect_asian_cycle(int d, int ply) {
    if (d < 4 || !st || count<ALL_PIECES>(WHITE) > 16 || count<ALL_PIECES>(BLACK) > 16)
        return VALUE_DRAW;

    std::deque<StateInfo> states;
    const StateInfo* p = st;
    for (int i = 0; p && i <= d; ++i)
    {
        states.emplace_back(StateInfo{});
        StateInfo& local = states.back();
        local.checkersBB = p->checkersBB;
        local.pliesFromNull = p->pliesFromNull;
        local.move = p->move;
        local.capturedPiece = p->capturedPiece;
        for (Color c : {WHITE, BLACK})
        {
            local.blockersForKing[c] = p->blockersForKing[c];
            local.pinners[c] = p->pinners[c];
        }
        if (i == d || !p->previous || p->pliesFromNull <= 0 || !p->move.is_ok()
            || p->capturedPiece != NO_PIECE)
            break;
        p = p->previous;
    }
    if (int(states.size()) != d + 1)
        return VALUE_DRAW;
    for (int i = 0; i < d; ++i)
        states[i].previous = &states[i + 1];

    Position rollback{};
    rollback.board = board;
    rollback.byTypeBB = byTypeBB;
    rollback.byColorBB = byColorBB;
    std::copy(std::begin(pieceCount), std::end(pieceCount), std::begin(rollback.pieceCount));
    std::copy(std::begin(midEncoding), std::end(midEncoding), std::begin(rollback.midEncoding));
    rollback.st = &states.front();
    rollback.gamePly = gamePly;
    rollback.sideToMove = sideToMove;
    int ids[COLOR_NB] = {};
    std::fill(std::begin(rollback.idBoard), std::end(rollback.idBoard), 0);
    for (Square s = SQ_A0; s <= SQ_I9; ++s)
        if (board[s] != NO_PIECE)
            rollback.idBoard[s] = ids[color_of(board[s])]++;

    const Color us = sideToMove, them = ~us;
    u16 rooks[COLOR_NB] = {0xFFFF, 0xFFFF};
    u16 chase[COLOR_NB] = {0xFFFF, 0xFFFF};
    SkyChaseMap newChase[COLOR_NB];
    newChase[us] = rollback.asian_chased(us);
    for (int i = 0; i < d; ++i)
    {
        const Color mover = ~rollback.sideToMove;
        StateInfo* cur = rollback.st;
        if (!chase[mover])
        {
            if (!chase[rollback.sideToMove])
                break;
            rollback.undo_move(cur->move, NO_PIECE, 0);
            rollback.st = cur->previous;
        }
        else if (cur->checkersBB)
        {
            // ASIAN checks clear the chase, unlike Chinese-like all-victim checks.
            chase[mover] = 0;
            rooks[mover] = 0;
            rollback.undo_move(cur->move, NO_PIECE, 0);
            rollback.st = cur->previous;
        }
        else
        {
            SkyChaseMap oldChase = rollback.asian_chased(mover);
            u16 flag = 0;
            if (rooks[mover]
                && (rollback.blockers_for_king(rollback.sideToMove)
                    & rollback.pieces(rollback.sideToMove, ROOK)))
            {
                Bitboard knights = rollback.pinners(mover) & rollback.pieces(KNIGHT);
                while (knights)
                {
                    Square s = pop_lsb(knights);
                    Bitboard b = between_bb(rollback.king_square(rollback.sideToMove), s) ^ s;
                    s = pop_lsb(b);
                    if (rollback.piece_on(s) == make_piece(rollback.sideToMove, ROOK))
                        flag |= u16(1u << rollback.idBoard[s]);
                }
            }
            rollback.undo_move(cur->move, NO_PIECE, 0);
            rollback.st = cur->previous;

            // The cached relation is intentionally used BEFORE refreshing it.
            // Subtract pairs first, then collapse to victims (same attacker/victim).
            u16 victims = oldChase.exact_diff(newChase[mover]).victims();
            newChase[mover] = rollback.asian_chased(mover);
            if (i == d - 2)
                victims &= u16(~newChase[mover].victims());
            rooks[mover] &= victims & flag;
            chase[mover] &= victims;
        }
    }

    if ((!chase[us] && !chase[them]) || (rooks[us] && rooks[them]))
        return VALUE_DRAW;
    if (rooks[us])
        return mated_in(ply);
    if (rooks[them])
        return mate_in(ply);
    return !chase[us] ? mate_in(ply) : !chase[them] ? mated_in(ply) : VALUE_DRAW;
}

}  // namespace Stockfish
