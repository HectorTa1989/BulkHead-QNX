// SPDX-License-Identifier: Apache-2.0
// aiperc: the "anytime" neural risk estimator. Receives radar snapshots from brakectl over message passing and runs as
// many of the network's three early-exit stages as its time budget allows. Advisory only (see brakectl.cpp).
//
// Budget: on QNX the worker runs under SCHED_SPORADIC (plat::set_budget_pct). Under CPU contention a smaller budget
// means fewer stages complete before the request deadline, so accuracy degrades gracefully instead of the answer
// being late. On the Linux reference build the budget is EMULATED by sleeping (labelled in the telemetry platform).
//
// The toy network is tiny, so each stage is repeated `repeat` times so that a full 3-stage inference costs about
// AI_FULL_COST_US on this machine: a stand-in for a larger model, to make budget effects visible. Stated in the docs.
#include <cmath>
#include <thread>

#include "../common/hooks.hpp"
#include "../common/nn.hpp"
#include "../common/params.hpp"
#include "../common/runtime.hpp"
#include "../common/service.hpp"
#include "../platform/platform.hpp"

namespace bh {
namespace {

constexpr int AI_FULL_COST_US = 2000;
volatile float g_sink;

int64_t run_stages(NNState& st, int repeat, int stages) {  // returns elapsed ns
    int64_t t0 = plat::now_ns();
    for (int s = 0; s < stages; ++s) {
        NNState w = st;
        for (int r = 0; r < repeat; ++r) { w = st; nn_step(w); g_sink = w.risk; }
        st = w;
    }
    return plat::now_ns() - t0;
}

}  // namespace

int aiperc_run(volatile bool* stop) {
    Shared* sh = shared();
    plat::set_thread_name("aiperc");
    plat::rt_setup({PRIO_AI, 0, false});
    plat::SvcServer srv;
    if (!srv.open("aiperc")) return 1;

    // Calibrate: pick `repeat` so that three stages cost about AI_FULL_COST_US, and measure per-stage cost.
    NNState probe; nn_begin(probe, 50.f, 20.f, 20.f);
    int64_t one = 0;
    for (int i = 0; i < 200; ++i) { NNState p = probe; one += run_stages(p, 1, 3); }
    one = one / 200; if (one < 50) one = 50;
    const int repeat = (int)std::max<int64_t>(1, (int64_t)AI_FULL_COST_US * 1000 / one);
    int64_t est[NN_STAGES]; for (int i = 0; i < NN_STAGES; ++i) est[i] = (int64_t)AI_FULL_COST_US * 1000 * nn_macs(i) / (nn_macs(0) + nn_macs(1) + nn_macs(2));

    int applied_pct = 100;
    const bool real_budget = true;
    (void)real_budget;
    bool budget_ok = true;
    while (!*stop) {
        beat(HB_AIPERC);
        int pct = sh->ai_budget_pct.load(std::memory_order_relaxed);
        if (pct != applied_pct) { budget_ok = plat::set_budget_pct(pct); applied_pct = pct; }
        union { uint32_t type; AdviceReq a; ChaosReq c; unsigned char raw[64]; } m;
        uint64_t from = 0;
        int n = srv.recv(&m, sizeof m, 20 * 1000000LL, &from);
        if (n < (int)sizeof(uint32_t)) continue;
        if (m.type == MSG_ADVICE && n >= (int)sizeof(AdviceReq)) {
            int64_t t0 = plat::now_ns(), deadline = t0 + (int64_t)m.a.budget_us * 1000;
            NNState st; nn_begin(st, m.a.range_m, m.a.own_v, m.a.closing);
            int done = 0;
            while (done < NN_STAGES && plat::now_ns() + est[done] <= deadline) {
                int64_t el = run_stages(st, repeat, 1);
                est[done] = (est[done] * 3 + el) / 4;
                if (!budget_ok && applied_pct < 100 && applied_pct > 0) {  // emulated budget (Linux reference only)
                    int64_t pause = el * (100 - applied_pct) / applied_pct;
                    timespec ts{(time_t)(pause / 1000000000LL), (long)(pause % 1000000000LL)};
                    nanosleep(&ts, nullptr);
                }
                ++done;
            }
            AdviceResp rp{MSG_ADVICE, m.a.seq, done ? st.risk : 0.0f, done, (uint32_t)((plat::now_ns() - t0) / 1000)};
            srv.reply(from, &rp, sizeof rp);
        } else if (m.type == MSG_CHAOS && n >= (int)sizeof(ChaosReq)) {
            hook_execute(m.c, srv, from);
        } else if (m.type == MSG_PING) {
            uint32_t pong[4] = {MSG_PING, 0, 0, 0};
            srv.reply(from, pong, sizeof pong);
        }
    }
    return 0;
}

}  // namespace bh

BH_SERVICE_MAIN(aiperc_run)
