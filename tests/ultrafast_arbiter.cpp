// Standalone match arbiter using the unchanged Pikafish legality and rule judge.
// Link against the engine objects except main.o; no NNUE or searching is used.
#include <deque>
#include <iostream>
#include <sstream>
#include <string>
#include "attacks.h"
#include "movegen.h"
#include "position.h"
#include "uci.h"
#include "skyrule.h"

using namespace Stockfish;

int main() {
    Attacks::init();
    Position::init();
    Position pos;
    std::deque<StateInfo> states(1);
    pos.set(StartFEN, &states.back());
    std::string line;
    while (std::getline(std::cin, line)) {
        std::istringstream input(line);
        std::string command;
        input >> command;
        if (command == "quit") break;
        if (command == "rule") {
            std::string rule;
            input >> rule;
            if (rule == "AsianRule") RuleConfig::repetitionRule = RuleConfig::RepetitionRule::ASIAN;
            else if (rule == "SkyRule") RuleConfig::repetitionRule = RuleConfig::RepetitionRule::SKY;
            else if (rule == "ComputerRule") RuleConfig::repetitionRule = RuleConfig::RepetitionRule::COMPUTER;
            else { std::cout << "error unknown rule" << std::endl; continue; }
            command = "state";
        }
        if (command == "reset") {
            std::string fen;
            std::getline(input >> std::ws, fen);
            states.clear();
            states.emplace_back();
            if (auto err = pos.set(fen, &states.back())) {
                std::cout << "error " << err->what() << std::endl;
                continue;
            }
        } else if (command == "play") {
            std::string text;
            input >> text;
            Move move = UCIEngine::to_move(pos, text);
            if (move == Move::none()) {
                std::cout << "error illegal " << text << std::endl;
                continue;
            }
            states.emplace_back();
            pos.do_move(move, states.back());
        } else if (command != "state") {
            std::cout << "error unknown command" << std::endl;
            continue;
        }
        MoveList<ALL> legal(pos);
        Value value = VALUE_DRAW;
        bool ruled = pos.rule_judge(value, 0, false);
        int result = ruled ? (value > 0 ? 1 : value < 0 ? -1 : 0) : 2;
        if (legal.size() == 0) result = -1; // Xiangqi stalemate is a loss.
        std::cout << "state " << (pos.side_to_move() == WHITE ? "w" : "b")
                  << ' ' << result << ' ' << ruled << ' ' << pos.fen() << " |";
        for (auto move : legal) std::cout << ' ' << UCIEngine::move(move);
        std::cout << std::endl;
    }
}
