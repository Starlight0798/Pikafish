#ifndef SKYRULE_H_INCLUDED
#define SKYRULE_H_INCLUDED

#include "types.h"

namespace Stockfish {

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

// The trial notice (2026-12-25) orders check > mate threat > chase.
// Non-king blocks preserve a chase without advancing it.
enum class SkyMove : u8 { Unknown, Idle, Check, Kill, Chase, Evasion, Unpin };

// The TT key includes all three restrictions: general bans, actual
// checkers, and mixed bans that apply only to the continuing mover.
enum SkyLimit : u32 {
    SkyNone = 0, SkyCheck = 1, SkyKill = 2, SkyChase = 4,
    SkyMixed = SkyCheck | SkyKill | SkyChase, SkyDraw = 8, SkyUnknown = 16
};

constexpr int SkySingleShift = 5;  // Three kinds restricted to one mover
constexpr int SkyCheckerShift = 8; // Sixteen actual checker bits
constexpr int SkyMoverShift = 24;  // Four-bit mover ID in square order

struct SkyStreak {
    SkyLimit pure = SkyNone;
    SkyLimit mixed = SkyNone;
    bool sixChecks = false;
};

}  // namespace Stockfish

#endif  // SKYRULE_H_INCLUDED
