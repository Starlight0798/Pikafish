// Regression cases for the optional SkyRule classifier and immutable history.
// Link with engine objects except main.o; no NNUE is required.
#include <array>
#include <cstring>
#include <deque>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <thread>
#include <vector>
#include "attacks.h"
#include "position.h"
#include "skyrule.h"
#include "uci.h"

using namespace Stockfish;

namespace Stockfish {
struct SkyRuleTestAccess {
    static void blocked_check_baseline() {
        Position pos;
        StateInfo beforeState{}, afterState{};
        if (pos.set("4rk3/9/9/n8/9/R8/9/9/9/3AK4 w - - 0 1", &beforeState))
            throw std::runtime_error("invalid blocked-check fixture");
        int ids[COLOR_NB] = {};
        for (Square s = SQ_A0; s <= SQ_I9; ++s)
            if (pos.piece_on(s) != NO_PIECE)
                pos.idBoard[s] = ids[color_of(pos.piece_on(s))]++;
        const auto before = pos.sky_chased(WHITE);
        Move block = UCIEngine::to_move(pos, "d0e1");
        if (block == Move::none()) throw std::runtime_error("illegal check block");
        const int id = pos.idBoard[block.from_sq()];
        pos.do_move(block, afterState);
        pos.idBoard[block.to_sq()] = id;
        const auto after = pos.sky_chased(WHITE);
        if (!before.victims() || after.exact_diff(before).victims())
            throw std::runtime_error("blocking check manufactured a new chase");
        std::cout << "PASS blocking-check chase baseline\n";
    }
};
}

struct Case {
    const char* name;
    const char* fen;
    const char* cycle;
    int sky; // Side-to-move result: -1 loss, 0 draw, +1 win; 2 ongoing.
    int computerAfterTwo;
};

int sign(Value value) { return value > 0 ? 1 : value < 0 ? -1 : 0; }

int main() {
    Attacks::init();
    Position::init();
    const Case cases[] = {
      {"quiet repetition", "4k4/9/9/9/4P4/9/9/9/9/4K4 w - - 0 1",
       "e0d0 e9f9 d0e0 f9e9", 0, 0},
      {"perpetual red check", "4k4/3R5/9/9/4P4/9/9/9/9/4K4 w - - 0 1",
       "d8e8 e9d9 e8d8 d9e9", -1, -1},
      {"perpetual red chase", "4k4/9/1n7/9/4P4/R8/9/9/9/4K4 w - - 0 1",
       "a4b4 b7a5 b4a4 a5b7", -1, -1},
      {"perpetual black check", "4k4/9/9/9/9/4p4/9/9/3r5/4K4 b - - 0 1",
       "d1e1 e0d0 e1d1 d0e0", -1, -1},
      {"black check with red to move", "4k4/9/9/9/4p4/9/9/9/4r4/4K4 w - - 0 1",
       "e0d0 e1d1 d0e0 d1e1", 1, 1},
      {"red check/chase", "4k4/R8/9/n8/4P4/9/9/9/9/4K4 w - - 0 1",
       "a8e8 e9d9 e8a8 d9e9", -1, 0},
    };
    for (const auto& test : cases) {
        Position pos;
        std::deque<StateInfo> states(1);
        if (pos.set(test.fen, &states.back())) throw std::runtime_error("invalid fixture FEN");
        auto playCycle = [&] {
            std::istringstream moves(test.cycle);
            for (std::string text; moves >> text;) {
                Move move = UCIEngine::to_move(pos, text);
                if (move == Move::none()) throw std::runtime_error(std::string(test.name) + ": illegal " + text);
                states.emplace_back();
                pos.do_move(move, states.back());
            }
        };
        auto check = [&](RuleConfig::RepetitionRule rule, int expected) {
            RuleConfig::repetitionRule = rule;
            const std::string fen = pos.fen();
            const Key key = pos.key();
            std::vector<std::array<unsigned char, sizeof(StateInfo)>> saved(states.size());
            for (size_t i = 0; i < states.size(); ++i)
                std::memcpy(saved[i].data(), &states[i], sizeof(StateInfo));
            auto verify = [&] {
                Value value = VALUE_NONE;
                bool ruled = pos.rule_judge(value, 0, false);
                int actual = ruled ? sign(value) : 2;
                if (actual != expected) throw std::runtime_error(std::string(test.name) + ": expected "
                  + std::to_string(expected) + " got " + std::to_string(actual));
            };
            verify();
            // Root history is shared by engine threads. Exercise concurrent readers.
            std::vector<std::thread> readers;
            for (int i = 0; i < 4; ++i)
                readers.emplace_back([&] { for (int j = 0; j < 20; ++j) verify(); });
            for (auto& reader : readers) reader.join();
            if (pos.fen() != fen || pos.key() != key) throw std::runtime_error("position changed during judgment");
            for (size_t i = 0; i < states.size(); ++i)
                if (std::memcmp(saved[i].data(), &states[i], sizeof(StateInfo)))
                    throw std::runtime_error("shared history changed during judgment");
        };
        playCycle();
        check(RuleConfig::RepetitionRule::COMPUTER, 2);
        check(RuleConfig::RepetitionRule::SKY, test.sky);
        check(RuleConfig::RepetitionRule::ASIAN,
              std::string(test.name) == "red check/chase" ? 0 : test.sky);
        playCycle();
        check(RuleConfig::RepetitionRule::COMPUTER, test.computerAfterTwo);
        check(RuleConfig::RepetitionRule::SKY, test.sky);
        check(RuleConfig::RepetitionRule::ASIAN,
              std::string(test.name) == "red check/chase" ? 0 : test.sky);
        // A search null move is legal only when the side to move is not in check.
        if (!pos.checkers()) {
            StateInfo nullState;
            pos.do_null_move(nullState);
            check(RuleConfig::RepetitionRule::SKY, 2);
            pos.undo_null_move();
            check(RuleConfig::RepetitionRule::SKY, test.sky);
        }
        std::cout << "PASS " << test.name << '\n';
    }
    SkyRuleTestAccess::blocked_check_baseline();
    RuleConfig::repetitionRule = RuleConfig::RepetitionRule::COMPUTER;
    std::cout << "PASS all rule and immutable-history regressions\n";
}
