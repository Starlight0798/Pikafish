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

#include "thread.h"

#include <algorithm>
#include <cassert>
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <map>
#include <memory>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>

#include "bitboard.h"
#include "history.h"
#include "memory.h"
#include "movegen.h"
#include "position.h"
#include "search.h"
#include "types.h"
#include "uci.h"
#include "ucioption.h"

namespace Stockfish {

// Constructor launches the thread and waits until it goes to sleep
// in idle_loop(). Note that 'searching' and 'exit' should be already set.
Thread::Thread(Search::SharedState&                   sharedState,
               std::unique_ptr<Search::SearchManager> sm,
               usize                                  n,
               usize                                  numaN,
               usize                                  totalNumaCount,
               OptionalThreadToNumaNodeBinder         binder) :
    idx(n),
    idxInNuma(numaN),
    totalNuma(totalNumaCount),
    stdThread(
      create_native_thread(NativeThreadOptions{}.setLargeStack(true), &Thread::idle_loop, this)) {

    if (!stdThread.joinable())
    {
        std::cerr << "Failed to create search thread\n";
        std::exit(EXIT_FAILURE);
    }

    wait_for_search_finished();

    run_custom_job([this, &binder, &sharedState, &sm, n]() {
        // Use the binder to [maybe] bind the threads to a NUMA node before doing
        // the Worker allocation. Ideally we would also allocate the SearchManager
        // here, but that's minor.
        this->numaAccessToken = binder();
        this->worker          = make_unique_large_page<Search::Worker>(
          sharedState, std::move(sm), n, idxInNuma, totalNuma, this->numaAccessToken);
    });

    wait_for_search_finished();
}


// Destructor wakes up the thread in idle_loop() and waits
// for its termination. Thread should be already waiting.
Thread::~Thread() {

    assert(!searching);

    exit = true;
    start_searching();
    stdThread.join();
}

// Wakes up the thread that will start the search
void Thread::start_searching() {
    assert(worker != nullptr);
    run_custom_job([this]() { worker->start_searching(); });
}

// Clears the histories for the thread worker (usually before a new game)
void Thread::clear_worker() {
    assert(worker != nullptr);
    run_custom_job([this]() { worker->clear(); });
}

// Blocks on the condition variable until the thread has finished searching
void Thread::wait_for_search_finished() {

    std::unique_lock<std::mutex> lk(mutex);
    cv.wait(lk, [&] { return !searching; });
}

// Launching a function in the thread
void Thread::run_custom_job(std::function<void()> f) {
    {
        std::unique_lock<std::mutex> lk(mutex);
        cv.wait(lk, [&] { return !searching; });
        jobFunc   = std::move(f);
        searching = true;
    }
    cv.notify_one();
}

void Thread::ensure_network_replicated() { worker->ensure_network_replicated(); }

// Thread gets parked here, blocked on the condition variable
// when the thread has no work to do.

void Thread::idle_loop() {
    while (true)
    {
        std::unique_lock<std::mutex> lk(mutex);
        searching = false;
        cv.notify_one();  // Wake up anyone waiting for search finished
        cv.wait(lk, [&] { return searching; });

        if (exit)
            return;

        std::function<void()> job = std::move(jobFunc);
        jobFunc                   = nullptr;

        lk.unlock();

        if (job)
            job();
    }
}

Search::SearchManager* ThreadPool::main_manager() { return main_thread()->worker->main_manager(); }

u64 ThreadPool::nodes_searched() const {
    if (!ponderId)
        return accumulate(&Search::Worker::nodes);

    const bool second = secondarySelected;
    u64        total  = 0;
    for (auto& th : threads)
        if ((th->id() >= split) == second)
            total += th->worker->nodes.load(std::memory_order_relaxed);
    return total;
}

static usize next_power_of_two(u64 count) { return count > 1 ? 2ULL << msb(count - 1) : 1; }

// Creates/destroys threads to match the requested number.
// Created and launched threads will immediately go to sleep in idle_loop.
// Upon resizing, threads are recreated to allow for binding if necessary.
void ThreadPool::set(const NumaConfig&                           numaConfig,
                     Search::SharedState                         sharedState,
                     const Search::SearchManager::UpdateContext& updateContext) {

    if (threads.size() > 0)  // destroy any existing thread(s)
    {
        main_thread()->wait_for_search_finished();

        threads.clear();

        boundThreadToNumaNode.clear();
    }

    const usize requested = sharedState.options["Threads"];

    if (requested > 0)  // create new thread(s)
    {
        // Binding threads may be problematic when there's multiple NUMA nodes and
        // multiple Stockfish instances running. In particular, if each instance
        // runs a single thread then they would all be mapped to the first NUMA node.
        // This is undesirable, and so the default behaviour (i.e. when the user does not
        // change the NumaConfig UCI setting) is to not bind the threads to processors
        // unless we know for sure that we span NUMA nodes and replication is required.
        const std::string numaPolicy(sharedState.options["NumaPolicy"]);
        const bool        doBindThreads = [&]() {
            if (numaPolicy == "none")
                return false;

            if (numaPolicy == "auto")
                return numaConfig.suggests_binding_threads(requested);

            // numaPolicy == "system", or explicitly set by the user
            return true;
        }();

        std::map<NumaIndex, usize> counts;
        boundThreadToNumaNode = doBindThreads
                                ? numaConfig.distribute_threads_among_numa_nodes(requested)
                                : std::vector<NumaIndex>{};

        if (boundThreadToNumaNode.empty())
            counts[0] = requested;  // Pretend all threads are part of numa node 0
        else
            for (usize i = 0; i < boundThreadToNumaNode.size(); ++i)
                counts[boundThreadToNumaNode[i]]++;

        sharedState.sharedHistories.clear();
        for (auto pair : counts)
        {
            NumaIndex numaIndex = pair.first;
            u64       count     = pair.second;
            auto      f         = [&]() {
                sharedState.sharedHistories.try_emplace(numaIndex, next_power_of_two(count));
            };
            if (doBindThreads)
                numaConfig.execute_on_numa_node(numaIndex, f);
            else
                f();
        }

        auto threadsPerNode = counts;
        counts.clear();

        assert(threads.size() == 0);

        while (threads.size() < requested)
        {
            const usize     threadId      = threads.size();
            const NumaIndex numaId        = doBindThreads ? boundThreadToNumaNode[threadId] : 0;
            auto            create_thread = [&]() {
                auto manager =
                  threadId == 0 ? std::make_unique<Search::SearchManager>(updateContext) : nullptr;

                // When not binding threads we want to force all access to happen
                // from the same NUMA node, because in case of NUMA replicated memory
                // accesses we don't want to trash cache in case the threads get scheduled
                // on the same NUMA node.
                auto binder = doBindThreads ? OptionalThreadToNumaNodeBinder(numaConfig, numaId)
                                            : OptionalThreadToNumaNodeBinder(numaId);

                threads.emplace_back(std::make_unique<Thread>(sharedState, std::move(manager),
                                                              threadId, counts[numaId]++,
                                                              threadsPerNode[numaId], binder));
            };

            // Ensure the worker thread inherits the intended NUMA affinity at creation.
            if (doBindThreads)
                numaConfig.execute_on_numa_node(numaId, create_thread);
            else
                create_thread();
        }

        main_manager()->clear();
        main_thread()->wait_for_search_finished();
    }
}


// Sets threadPool data to initial values
void ThreadPool::clear() {
    if (threads.empty())
        return;

    for (auto&& th : threads)
        th->clear_worker();

    for (auto&& th : threads)
        th->wait_for_search_finished();

    main_manager()->clear();
}

void ThreadPool::run_on_thread(usize threadId, std::function<void()> f) {
    assert(threads.size() > threadId);
    threads[threadId]->run_custom_job(std::move(f));
}

void ThreadPool::wait_on_thread(usize threadId) {
    assert(threads.size() > threadId);
    threads[threadId]->wait_for_search_finished();
}

usize ThreadPool::num_threads() const { return threads.size(); }

static Search::RootMoves allowed_roots(Position& pos, const Search::LimitsType& limits) {
    Search::RootMoves rootMoves;

    for (const auto& uciMove : limits.searchmoves)
    {
        auto move = UCIEngine::to_move(pos, uciMove);

        if (move != Move::none())
            rootMoves.emplace_back(move);
    }

    if (rootMoves.empty())
        for (const auto& m : MoveList<ALL>(pos))
            rootMoves.emplace_back(m);

    // Apply the guard after parsing searchmoves, before any worker (or an
    // immediate stop) can select a root move. Do not repopulate a filtered list.
    if (const auto limit = pos.sky_limit(); limit && limit != SkyDraw)
        rootMoves.erase(std::remove_if(rootMoves.begin(), rootMoves.end(),
                                       [&](const Search::RootMove& rm) {
                                           return pos.sky_forbidden(rm.pv[0], limit);
                                       }),
                        rootMoves.end());
    return rootMoves;
}

// Copy both histories before returning to the command loop. No worker keeps
// pointers into the caller's positions. A rejected pair starts neither root.
bool ThreadPool::start_thinking(Position& pos, Search::LimitsType limits, Position* secondary, u32 id) {
    main_thread()->wait_for_search_finished();
    auto rootMoves = allowed_roots(pos, limits);
    auto otherMoves = secondary ? allowed_roots(*secondary, limits) : Search::RootMoves{};
    if (secondary && (rootMoves.empty() || otherMoves.empty() || size() < 4))
        return false;

    // Snapshot before tm.init() can convert the main worker's limits to nodes.
    fastHit = {};
    if (limits.ponderMode)
    {
        const auto& options = main_thread()->worker->options;
        fastHit.enabled = options[secondary ? "WB_FastHitDual" : "WB_FastHitSingle"];
        fastHit.eligible = fastHit.enabled && limits.pureMovetime && !limits.npmsec
                        && !options["nodestime"];
        fastHit.timing  = options["WB_FastHitTiming"];
        fastHit.startUs = limits.startTimeUs;
        fastHit.budget  = limits.movetime;
    }

    split             = size() - (secondary ? size() / 4 : 0);
    ponderId          = id;
    secondarySelected = false;
    main_manager()->stopOnPonderhit = stop = false;
    main_manager()->ponder                 = limits.ponderMode;
    main_manager()->callsCnt               = 0;
    increaseDepth = true;

    for (auto&& th : threads)
    {
        th->run_custom_job([&, worker = th.get()]() {
            const bool second = worker->id() >= split;
            auto&      root   = second ? *secondary : pos;
            auto&      w      = *worker->worker;
            w.limits          = limits;
            w.firstIterationReady = false;
            w.completedDepth = 0;
            w.nodes = w.bestMoveChanges = 0;
            w.nmpMinPly = w.rootDepth = 0;
            w.rootMoves = second ? otherMoves : rootMoves;
            w.rootPos.set(root);
            w.rootPos.copy_state_infos(root);
        });
    }

    for (auto&& th : threads)
        th->wait_for_search_finished();

    if (secondary)
        sync_cout << "info string wbponder id " << id << " ready primary " << split
                  << " secondary " << size() - split << sync_endl;
    main_thread()->start_searching();
    return true;
}

bool ThreadPool::selected_ready() const {
    if (!secondarySelected)
        return main_thread()->worker->firstIterationReady;
    return std::any_of(threads.begin() + split, threads.end(),
                       [](const auto& th) { return th->worker->firstIterationReady.load(); });
}

bool ThreadPool::ponderhit(u32 id, bool secondary) {
    std::lock_guard lock(ponderTransition);
    if (id != ponderId || !main_manager()->ponder || stop)
        return false;

    // Select before sampling readiness or releasing either exit from the wait.
    secondarySelected = secondary;
    auto& h = fastHit;
    h.branch = secondary ? 2 : 1;
    if (h.eligible || h.timing)
    {
        h.elapsedUs = now_us() - h.startUs;
        h.ready     = selected_ready();
        h.applied   = h.eligible && h.ready && h.elapsedUs / 1000 >= h.budget;
        if (h.applied)
        {
            if (h.timing)
                h.stopUs = now_us();
            stop = true;
        }
    }
    main_manager()->ponder = false;
    return true;
}

void ThreadPool::request_stop() {
    std::lock_guard lock(ponderTransition);
    stop = true;
}

ThreadPool::FastHit ThreadPool::finish_ponder() {
    std::lock_guard lock(ponderTransition);
    stop = true;
    return fastHit;
}

void ThreadPool::FastHit::report(i64 mainUs, i64 joinedUs, i64 selectedUs) const {
    if (!timing || !branch)
        return;

    const char* reason = !enabled                       ? "disabled"
                       : !eligible                      ? "limits"
                       : elapsedUs / 1000 < budget      ? "early"
                       : !ready                         ? "not_ready"
                                                        : "applied";
    const i64 finalize = selectedUs < 0 ? -1 : now_us() - selectedUs;
    sync_cout << "info string wbfasthit_v1 eligible " << int(eligible) << " applied " << int(applied)
              << " reason " << reason << " elapsed_us " << elapsedUs << " branch " << branch
              << " ready " << int(ready) << " stop_to_main_us " << (applied ? mainUs - stopUs : -1)
              << " join_us " << (mainUs < 0 ? -1 : joinedUs - mainUs)
              << " select_us " << (joinedUs < 0 ? -1 : selectedUs - joinedUs)
              << " finalize_us " << finalize << sync_endl;
}

Thread* ThreadPool::get_best_thread(bool completedOnly) const {

    const bool second = secondarySelected;
    const auto first  = second ? threads.begin() + split : threads.begin();
    const auto last   = second ? threads.end() : threads.begin() + split;
    const auto eligible = [completedOnly](const auto& th) {
        return !completedOnly || th->worker->completedDepth > 0;
    };
    Thread* bestThread = std::find_if(first, last, eligible)->get();
    Value   minScore   = VALUE_INFINITE;

    std::unordered_map<Move, i64, Move::MoveHash> votes(
      2 * std::min(size(), bestThread->worker->rootMoves.size()));

    for (auto it = first; it != last; ++it)
    {
        if (!eligible(*it))
            continue;
        auto& w = *(*it)->worker;
        if (completedOnly)
        {
            w.rootMoves.swap(w.completedPVs);
            w.rootDepth = w.completedDepth;
        }
        minScore = std::min(minScore, w.rootMoves[0].score);
    }

    // Vote only among workers searching the selected root.
    for (auto it = first; it != last; ++it)
    {
        if (!eligible(*it))
            continue;
        const auto& best = (*it)->worker->rootMoves[0];
        votes[best.pv[0]] += best.score - minScore + 14;
    }

    for (auto it = first; it != last; ++it)
    {
        const auto& th = *it;
        if (!eligible(th))
            continue;
        const auto& bestThreadMove = bestThread->worker->rootMoves[0];
        const auto& newThreadMove  = th->worker->rootMoves[0];

        const auto bestThreadMoveVote = votes[bestThreadMove.pv[0]];
        const auto newThreadMoveVote  = votes[newThreadMove.pv[0]];

        // Aborted (d1) searches may lead to inexact win (or loss) scores.
        const bool bestThreadDecisive =
          is_decisive(bestThreadMove.score) && !bestThreadMove.is_inexact();
        const bool newThreadDecisive =
          is_decisive(newThreadMove.score) && !newThreadMove.is_inexact();

        if (bestThreadDecisive)
        {
            // Make sure we pick the shortest mate / TB conversion.
            if (newThreadDecisive && std::abs(newThreadMove.score) > std::abs(bestThreadMove.score))
            {
                assert((is_win(bestThreadMove.score) && is_win(newThreadMove.score))
                       || (is_loss(bestThreadMove.score) && is_loss(newThreadMove.score)));

                bestThread = th.get();
            }
        }
        else if (newThreadDecisive
                 || (newThreadMove.score != -VALUE_INFINITE && !is_loss(newThreadMove.score)
                     && (newThreadMoveVote > bestThreadMoveVote
                         || (newThreadMoveVote == bestThreadMoveVote
                             && newThreadMove.pv.size() > bestThreadMove.pv.size()))))
            bestThread = th.get();
    }

    return bestThread;
}


// Start non-main threads.
// Will be invoked by main thread after it has started searching.
void ThreadPool::start_searching() {

    for (auto&& th : threads)
        if (th != threads.front())
            th->start_searching();
}


// Wait for non-main threads
void ThreadPool::wait_for_search_finished() const {

    for (auto&& th : threads)
        if (th != threads.front())
            th->wait_for_search_finished();
}

std::vector<usize> ThreadPool::get_bound_thread_to_numa_node() const {
    return boundThreadToNumaNode;
}

std::vector<usize> ThreadPool::get_bound_thread_count_by_numa_node() const {
    std::vector<usize> counts;

    if (!boundThreadToNumaNode.empty())
    {
        NumaIndex highestNumaNode = 0;
        for (NumaIndex n : boundThreadToNumaNode)
            if (n > highestNumaNode)
                highestNumaNode = n;

        counts.resize(highestNumaNode + 1, 0);

        for (NumaIndex n : boundThreadToNumaNode)
            counts[n] += 1;
    }

    return counts;
}

usize ThreadPool::numa_nodes() const {
    std::unordered_set<usize> seen;
    for (NumaIndex n : boundThreadToNumaNode)
        seen.insert(n);
    return std::max(seen.size(), usize(1));
}

void ThreadPool::ensure_network_replicated() {
    for (auto&& th : threads)
        th->ensure_network_replicated();
}

}  // namespace Stockfish
