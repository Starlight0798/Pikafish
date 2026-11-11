#ifndef SKYRULE_H_INCLUDED
#define SKYRULE_H_INCLUDED

#include "types.h"

namespace Stockfish {

namespace RuleConfig {
enum class RepetitionRule { COMPUTER, SKY, ASIAN };
// The engine stops and joins searches before changing this setting.
inline RepetitionRule repetitionRule = RepetitionRule::COMPUTER;
}  // namespace RuleConfig

// Exact (victim, attacker) relations, with compact identities per color.
struct SkyChaseMap {
    u16 attackers[16]{};

    void add(int victim, int attacker) {
        assert(victim >= 0 && victim < 16 && attacker >= 0 && attacker < 16);
        attackers[victim] |= u16(1u << attacker);
    }

    SkyChaseMap exact_diff(const SkyChaseMap& before) const {
        SkyChaseMap result;
        for (int i = 0; i < 16; ++i)
            result.attackers[i] = attackers[i] & ~before.attackers[i];
        return result;
    }

    u16 victims() const {
        u16 result = 0;
        for (int i = 0; i < 16; ++i)
            if (attackers[i])
                result |= u16(1u << i);
        return result;
    }

    u16 chasers() const {
        u16 result = 0;
        for (u16 ids : attackers)
            result |= ids;
        return result;
    }
};

// Per-call annotations only: never stored in the shared StateInfo history.
struct SkyMoveInfo {
    u16       victims = 0;
    u16       checkers = 0;
    u16       chasers = 0;
    PieceType movedType = NO_PIECE_TYPE;
};

}  // namespace Stockfish

#endif  // SKYRULE_H_INCLUDED
