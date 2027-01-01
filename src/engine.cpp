/*
  Stockfish, a UCI chess playing engine derived from Glaurung 2.1
  Copyright (C) 2004-2026 The Stockfish developers (see AUTHORS file)

  Stockfish is free software: you can redistribute it and/or modify
  it under the terms of the GNU General Public License as published by
  the Free Software Foundation, either version 3 of the License, or
  (at your option) any later version.

  Stockfish is distributed in the hope that it will be useful,
  but WITHOUT ANY WARRANTY; without even the implied warranty of
  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
  GNU General Public License for more details.

  You should have received a copy of the GNU General Public License
  along with this program.  If not, see <http://www.gnu.org/licenses/>.
*/

#include "engine.h"

#include <algorithm>
#include <cassert>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <memory>
#include <sstream>
#include <string_view>
#include <utility>
#include <vector>

#include "evaluate.h"
#include "misc.h"
#include "nnue/network.h"
#include "nnue/nnue_common.h"
#include "numa.h"
#include "perft.h"
#include "position.h"
#include "search.h"
#include "shm.h"
#include "types.h"
#include "uci.h"
#include "ucioption.h"

namespace Stockfish {

namespace NN = Eval::NNUE;

int MaxThreads = std::max(1024, 4 * int(get_hardware_concurrency()));

#ifdef PIKAFISH_M4
constexpr int DefaultThreads = 4;
constexpr int DefaultHashMB  = 256;
#else
constexpr int DefaultThreads = 1;
constexpr int DefaultHashMB  = 16;
#endif

// The default configuration will attempt to group L3 domains up to 32 threads.
// This size was found to be a good balance between the Elo gain of increased
// history sharing and the speed loss from more cross-cache accesses (see
// PR#6526). The user can always explicitly override this behavior.
constexpr NumaAutoPolicy DefaultNumaPolicy = BundledL3Policy{32};

Engine::Engine(std::optional<std::filesystem::path> path) :
    binaryDirectory(path ? CommandLine::get_binary_directory(*path) : std::filesystem::path{}),
    numaContext(NumaConfig::from_system(DefaultNumaPolicy)),
    threads(),
    networkFile{std::nullopt},
    network(load_default_network()) {

    pos.set(StartFEN);

    options.add(  //
      "Debug Log File", Option("", [](const Option& o) {
          start_logger(path_from_utf8(std::string(o)));
          return std::nullopt;
      }));

    options.add(  //
      "NumaPolicy", Option("auto", [this](const Option& o) {
          if (!set_numa_config_from_option(o))
          {
              sync_cout << "info string CRITICAL ERROR: NumaPolicy: invalid value '"
                        << std::string(o) << "'" << sync_endl;
              std::exit(EXIT_FAILURE);
          }
          return numa_config_information_as_string() + "\n"
               + thread_allocation_information_as_string();
      }));

    options.add(  //
      "Threads", Option(DefaultThreads, 1, MaxThreads, [this](const Option& o) {
          if (dirty || threads.num_threads() != usize(o))
              resize_threads();
          return thread_allocation_information_as_string();
      }));

    options.add(  //
      "Hash", Option(DefaultHashMB, 1, MaxHashMB, [this](const Option& o) {
          if (dirty || tt.size() != usize(o))
              set_tt_size(o);
          return std::nullopt;
      }));

    options.add(  //
      "Clear Hash", Option([this](const Option&) {
          search_clear();
          return std::nullopt;
      }));

    options.add(  //
      "Ponder", Option(false));

    options.add("WB_DualPonderV1", Option(false));
    options.add("WB_AtomicMissV1", Option(false));

    options.add(  //
      "MultiPV", Option(1, 1, MAX_MOVES));

    options.add("Move Overhead", Option(10, 0, 5000));

    options.add("nodestime", Option(0, 0, 10000));

    options.add("Repetition Rule", Option("SkyRule var SkyRule", "SkyRule"));

    options.add("UCI_ShowWDL", Option(false));

    options.add(  //
      "EvalFile", Option(EvalFileDefaultName, [this](const Option& o) {
          load_network(path_from_utf8(std::string(o)));
          return std::nullopt;
      }));

    resize_threads();
    dirty = false;
}

std::variant<u64, PositionSetError> Engine::perft(const std::string& fen, Depth depth) {
    verify_network();

    return Benchmark::perft(fen, depth);
}

void Engine::go(Search::LimitsType& limits) {
    finish_search();

    dirty = true;
    assert(limits.perft == 0);
    verify_network();

    // 'mate' alone does not end a search, and neither does the opponent's clock
    searchIsBounded =
      !limits.infinite
      && (limits.depth || limits.nodes || limits.movetime || limits.time[pos.side_to_move()]);

    arm_ponder(limits);
    threads.start_thinking(pos, limits);
}

// Only the command thread reads this snapshot. Workers mutate their own
// limits during time management, so never infer a deadline from a worker.
void Engine::arm_ponder(const Search::LimitsType& l) {
    ponderStart  = l.ponderMode ? l.startTime : 0;
    ponderBudget = l.ponderMode && l.movetime > 0 && !l.infinite && !l.use_time_management()
                      && !l.depth && !l.nodes && !l.mate && !l.npmsec && !options["nodestime"]
                   ? l.movetime : 0;
    threads.main_manager()->fastHit = ponderBudget != 0;
}

void Engine::promote_ponder() {
    // Branch selection must precede both stop and release of the ponder wait.
    if (ponderBudget && now() - ponderStart >= ponderBudget && threads.selected_ready())
        threads.stop = true;
    threads.main_manager()->ponder = false;
}

std::string Engine::dual_ponder(u32 id, const std::string& primary, const std::string& secondary,
                                TimePoint start, TimePoint movetime) {
    if (!options["WB_DualPonderV1"] || !options["Ponder"])
        return "disabled";
    if (threads.size() < 4)
        return "threads";
    if (primary == secondary || secondary.empty() || movetime <= 0)
        return "invalid-pair";
    Search::LimitsType limits;
    limits.startTime = start;
    limits.movetime  = movetime;
    return start_ponder(id, primary, secondary, limits);
}

std::string Engine::single_ponder(u32 id, const std::string& primary, Search::LimitsType limits) {
    if (!options["WB_AtomicMissV1"] || !options["Ponder"])
        return "disabled";
    return start_ponder(id, primary, {}, limits);
}

std::string Engine::start_ponder(u32 id, const std::string& primary, const std::string& secondary,
                                 Search::LimitsType limits) {
    if (id <= lastPonderId)
        return "stale-id";
    if (pendingPonderId || (threads.main_thread()->busy() && !threads.stop))
        return "busy";
    if (limits.use_time_management() && !limits.time[~pos.side_to_move()])
        return "clock";

    wait_for_search_finished();
    Value result;
    if (pos.rule_judge(result))
        return "terminal";

    // Both branches start at the same *opponent* position. Retain the move
    // ring and repetition filter, not just the FEN, and leave pos untouched.
    const auto limit = pos.sky_limit();
    auto branch = [&](const std::string& name) -> std::unique_ptr<Position> {
        auto move = UCIEngine::to_move(pos, name);
        if (move == Move::none() || (limit && pos.sky_forbidden(move, limit)))
            return nullptr;
        auto root = std::make_unique<Position>();
        if (root->set(pos))
            return nullptr;
        root->copy_state_infos(pos);
        root->do_move(move);
        if (root->rule_judge(result))
            return nullptr;
        return root;
    };
    auto first = branch(primary);
    if (!first)
        return "primary";
    auto second = secondary.empty() ? nullptr : branch(secondary);
    if (!secondary.empty() && !second)
        return "secondary";

    verify_network();
    limits.ponderMode = true;
    arm_ponder(limits);
    auto& manager = *threads.main_manager();
    ponderClock = {manager.tm, manager.originalTimeAdjust, manager.previousTimeReduction,
                   manager.iterValue};
    pendingPonderId = id;
    if (!threads.start_thinking(*first, limits, second.get(), id))
    {
        pendingPonderId = 0;
        return "no-reply";
    }
    dirty = true;
    searchIsBounded = !limits.infinite;
    lastPonderId = id;
    predictedFirst = primary;
    predictedSecond = secondary;
    return {};
}

std::string Engine::ponder_miss(u32 id, const std::string& actual, Search::LimitsType limits) {
    if (!options["WB_AtomicMissV1"] || !options["Ponder"])
        return "disabled";
    if (!id || pendingPonderId != id)
        return "inactive";
    if (actual == predictedFirst || actual == predictedSecond)
        return "predicted";
    if (limits.use_time_management() && !limits.time[~pos.side_to_move()])
        return "clock";
    // pos is still the common parent, including the repetition ring. Validate
    // before committing: a rejected miss must leave the ponder promotable.
    auto move = UCIEngine::to_move(pos, actual);
    if (move == Move::none() || UCIEngine::move(move) != actual)
        return "illegal";
    if (auto limit = pos.sky_limit(); limit && pos.sky_forbidden(move, limit))
        return "forbidden";
    auto& manager = *threads.main_manager();
    u64 generation;
    {
        // A worker callback may call stop(). Never hold this lock while
        // joining that worker or while running any engine callbacks.
        std::lock_guard lock(ponderTransition);
        if (!pendingPonderId.compare_exchange_strong(id, 0))
            return "inactive";
        generation = stopGeneration;
        manager.discardPonder = true;
        threads.stop = true;
    }
    wait_for_search_finished();
    manager.discardPonder = manager.ponder = false;
    searchIsBounded = true;
    manager.tm = ponderClock.tm;
    manager.originalTimeAdjust = ponderClock.adjust;
    manager.previousTimeReduction = ponderClock.reduction;
    manager.iterValue = ponderClock.scores;
    pos.do_move(move);
    sync_cout << "info string wbmiss id " << id << " ready" << sync_endl;
    go(limits);
    // A concurrent stop after commitment belongs to the new root, even
    // when it arrived before start_thinking cleared the previous stop.
    std::lock_guard lock(ponderTransition);
    if (generation != stopGeneration)
        threads.stop = true;
    return {};
}

bool Engine::dual_ponderhit(u32 id, bool secondary) {
    std::lock_guard lock(ponderTransition);
    if (!id || predictedSecond.empty() || !pendingPonderId.compare_exchange_strong(id, 0))
        return false;
    if (secondary)
        threads.select_secondary();
    promote_ponder();
    return true;
}

void Engine::stop() {
    std::lock_guard lock(ponderTransition);
    ++stopGeneration;
    pendingPonderId = 0;
    threads.stop = true;
}

void Engine::search_clear() {
    finish_search();

    if (!dirty)
        return;

    tt.clear(threads);  // initializes TT
    threads.clear();    // initializes histories

    dirty = false;
}

void Engine::set_on_update_no_moves(std::function<void(const Engine::InfoShort&)>&& f) {
    updateContext.onUpdateNoMoves = std::move(f);
}

void Engine::set_on_update_full(std::function<void(const Engine::InfoFull&)>&& f) {
    updateContext.onUpdateFull = std::move(f);
}

void Engine::set_on_iter(std::function<void(const Engine::InfoIter&)>&& f) {
    updateContext.onIter = std::move(f);
}

void Engine::set_on_bestmove(std::function<void(std::string_view, std::string_view)>&& f) {
    updateContext.onBestmove = std::move(f);
}

void Engine::set_on_start(std::function<void()>&& f) { updateContext.onStart = std::move(f); }

void Engine::set_on_verify_network(std::function<void(std::string_view)>&& f) {
    onVerifyNetwork = std::move(f);
}

void Engine::wait_for_search_finished() const { threads.main_thread()->wait_for_search_finished(); }

void Engine::finish_search() {
    if (!searchIsBounded || threads.main_manager()->ponder)
        stop();

    wait_for_search_finished();
}

std::optional<PositionSetError> Engine::set_position(const std::string&              fen,
                                                     const std::vector<std::string>& moves) {
    if (pendingPonderId)
        stop();
    auto err = pos.set(fen);
    if (err.has_value())
        return err;

    for (const auto& move : moves)
    {
        auto m = UCIEngine::to_move(pos, move);

        if (m == Move::none())
            return PositionSetError("Illegal move: " + move);

        pos.do_move(m);
    }

    return std::nullopt;
}

// modifiers

bool Engine::set_numa_config_from_option(const std::string& o) {
    if (o == "auto" || o == "system")
        numaContext.set_numa_config(NumaConfig::from_system(DefaultNumaPolicy));
    else if (o == "hardware")
        // Don't respect affinity set in the system.
        numaContext.set_numa_config(NumaConfig::from_system(DefaultNumaPolicy, false));
    else if (o == "none")
        numaContext.set_numa_config(NumaConfig{});
    else
    {
        auto parsed = NumaConfig::from_string(o);
        if (!parsed.has_value())
            return false;
        numaContext.set_numa_config(std::move(*parsed));
    }

    // Force reallocation of threads in case affinities need to change.
    resize_threads();
    threads.ensure_network_replicated();
    return true;
}

void Engine::resize_threads() {
    threads.wait_for_search_finished();
    threads.set(numaContext.get_numa_config(), {options, threads, tt, sharedHists, network},
                updateContext);

    // Reallocate the hash with the new threadpool size
    set_tt_size(options["Hash"]);
    dirty = false;  // threads.set clears histories, set_tt_size clears tt
    threads.ensure_network_replicated();
}

void Engine::set_tt_size(usize mb) {
    wait_for_search_finished();
    tt.resize(mb, threads);
}

void Engine::set_ponderhit(bool b) {
    std::lock_guard lock(ponderTransition);
    if (pendingPonderId && !predictedSecond.empty())
        return;  // A dual root requires an explicit branch and ID.
    if (b)
        threads.main_manager()->ponder = true;
    else if (threads.main_manager()->ponder && !threads.stop)
    {
        pendingPonderId = 0;
        promote_ponder();
    }
}

// network related

void Engine::verify_network() const {
    const auto file = path_from_utf8(std::string(options["EvalFile"]));
    network->verify(onVerifyNetwork, networkFile, file);

    auto statuses = network.get_status_and_errors();
    for (usize i = 0; i < statuses.size(); ++i)
    {
        const auto [status, error] = statuses[i];
        std::string message        = "Network replica " + std::to_string(i + 1) + ": ";
        if (status == SystemWideSharedConstantAllocationStatus::NoAllocation)
            message += "No allocation.";
        else if (status == SystemWideSharedConstantAllocationStatus::LocalMemory)
            message += "Local memory.";
        else if (status == SystemWideSharedConstantAllocationStatus::SharedMemory)
            message += "Shared memory.";
        else
            message += "Unknown status.";

        if (error.has_value())
            message += " " + *error;

        onVerifyNetwork(message);
    }
}

LazyNumaReplicatedSystemWide<NN::Network> Engine::load_default_network() {
    return {numaContext, get_default_network()};
}

LargePagePtr<Eval::NNUE::Network> Engine::get_default_network() {

    auto network_ = make_unique_large_page<NN::Network>();

    network_->load(binaryDirectory, std::filesystem::path{}, networkFile);

    return network_;
}

void Engine::load_network(const std::filesystem::path& file) {
    network.modify_and_replicate(
      [this, &file](NN::Network& network_) { network_.load(binaryDirectory, file, networkFile); });
    threads.clear();
    threads.ensure_network_replicated();
}

// utility functions

void Engine::trace_eval() const {
    std::unique_ptr<Position> p = std::make_unique<Position>();
    p->set(pos.fen());

    verify_network();

    sync_cout << "\n" << Eval::trace(*p, *network) << sync_endl;
}

const OptionsMap& Engine::get_options() const { return options; }
OptionsMap&       Engine::get_options() { return options; }

std::string Engine::fen() const { return pos.fen(); }

std::optional<PositionSetError> Engine::flip() { return pos.flip(); }

std::string Engine::visualize() const {
    std::stringstream ss;
    ss << pos;
    return ss.str();
}

int Engine::get_hashfull(int maxAge) const { return tt.hashfull(maxAge); }

std::vector<std::pair<usize, usize>> Engine::get_bound_thread_count_by_numa_node() const {
    auto                                 counts = threads.get_bound_thread_count_by_numa_node();
    const NumaConfig&                    cfg    = numaContext.get_numa_config();
    std::vector<std::pair<usize, usize>> ratios;
    NumaIndex                            n = 0;
    for (; n < counts.size(); ++n)
        ratios.emplace_back(counts[n], cfg.num_cpus_in_numa_node(n));
    if (!counts.empty())
        for (; n < cfg.num_numa_nodes(); ++n)
            ratios.emplace_back(0, cfg.num_cpus_in_numa_node(n));
    return ratios;
}

std::string Engine::get_numa_config_as_string() const {
    return numaContext.get_numa_config().to_string();
}

std::string Engine::numa_config_information_as_string() const {
    auto cfgStr = get_numa_config_as_string();
    return "Available processors: " + cfgStr;
}

std::string Engine::thread_binding_information_as_string() const {
    auto              boundThreadsByNode = get_bound_thread_count_by_numa_node();
    std::stringstream ss;
    if (boundThreadsByNode.empty())
        return ss.str();

    bool isFirst = true;

    for (auto&& [current, total] : boundThreadsByNode)
    {
        if (!isFirst)
            ss << ":";
        ss << current << "/" << total;
        isFirst = false;
    }

    return ss.str();
}

std::string Engine::thread_allocation_information_as_string() const {
    std::stringstream ss;

    usize threadsSize = threads.size();
    ss << "Using " << threadsSize << (threadsSize > 1 ? " threads" : " thread");

    auto boundThreadsByNodeStr = thread_binding_information_as_string();
    if (boundThreadsByNodeStr.empty())
        return ss.str();

    ss << " with NUMA node thread binding: ";
    ss << boundThreadsByNodeStr;

    return ss.str();
}
}
