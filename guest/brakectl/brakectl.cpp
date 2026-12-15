// SPDX-License-Identifier: Apache-2.0
// brakectl: the safety controller (doer/checker). Reads the radar, runs the independent rule-based AEB, accepts
// ADVISORY help from aiperc, writes the brake, and never blocks on anything non-critical.
//
// Containment rules implemented here (check each in review):
//  1. The control thread owns its vCPU (runmask), runs at the top priority band, has locked memory and a pre-faulted
//     stack, does no disk I/O and no printing.
//  2. Every interaction with the outside is time-bounded (TimerTimeout on QNX) or non-blocking. Talking to aiperc is
//     done by a SEPARATE helper thread; the control thread only reads the latest advice from a lock-free slot.
//  3. Asymmetric authority: advice can only add braking (arbitrate() in plant.hpp), is capped, and expires.
#include <atomic>
#include <thread>
#include <unistd.h>

#include "../common/params.hpp"
#include "../common/plant.hpp"
#include "../common/runtime.hpp"
#include "../common/service.hpp"
#include "../platform/platform.hpp"

namespace bh {
namespace {

template <class T>
struct SeqSlot {  // single-writer, lock-free, wait-free for the writer; the reader retries at most a few times
    std::atomic<uint32_t> seq{0};
    T v{};
    void write(const T& x) {
        uint32_t s = seq.load(std::memory_order_relaxed);
        seq.store(s + 1, std::memory_order_release);
        std::atomic_thread_fence(std::memory_order_release);
        v = x;
        seq.store(s + 2, std::memory_order_release);
    }
    bool read(T& out) const {
        for (int i = 0; i < 4; ++i) {
            uint32_t a = seq.load(std::memory_order_acquire);
            if (a & 1) continue;
            out = v;
            std::atomic_thread_fence(std::memory_order_acquire);
            if (seq.load(std::memory_order_relaxed) == a) return true;
        }
        return false;
    }
};
struct RadarSnap { float range, own_v, closing; };
struct Advice { float risk; int stage; int64_t ts_ns; };

struct Ctx {
    SeqSlot<RadarSnap> radar;
    SeqSlot<Advice> advice;
    volatile bool* stop;
};

int open_retry(const char* path, bool w, volatile bool* stop) {
    while (!*stop) {
        int h = plat::dev_open(path, w);
        if (h >= 0) return h;
        usleep(50000);
    }
    return -1;
}

void advice_thread(Ctx* c) {
    plat::set_thread_name("bk-advice");
    plat::rt_setup({PRIO_SAFETY - 10, 0, false});  // off the safety cpu, below the control thread
    Shared* sh = shared();
    plat::SvcClient cl;
    uint32_t seq = 0; int fails = 0; bool reported = false;
    int64_t next = plat::now_ns();
    while (!*c->stop) {
        next += 20 * 1000000LL;
        plat::sleep_until_ns(next);
        RadarSnap rs;
        if (!c->radar.read(rs)) continue;
        AdviceReq rq{MSG_ADVICE, ++seq, rs.range, rs.own_v, rs.closing, 6000};
        AdviceResp rp{};
        int r = cl.call("aiperc", &rq, sizeof rq, &rp, sizeof rp, 10 * 1000000LL);  // bounded: a hung aiperc costs us 10 ms in THIS thread only
        if (r == (int)sizeof rp && rp.type == MSG_ADVICE) {
            if (reported) { emit(SRC_BRAKECTL_AI, "ai_recovered", 0, "brakectl", "{}", "aiperc answering again after %d timeouts", fails); reported = false; }
            fails = 0;
            c->advice.write(Advice{rp.risk, rp.stage, plat::now_ns()});
            sh->ai.stage.store(rp.stage, std::memory_order_relaxed);
            sh->ai.risk.store(rp.risk, std::memory_order_relaxed);
            sh->ai.budget_pct.store(sh->ai_budget_pct.load(), std::memory_order_relaxed);
            sh->ai.last_ns.store(plat::now_ns(), std::memory_order_relaxed);
            sh->ai.state.store(1, std::memory_order_relaxed);
        } else {
            ++fails;
            sh->ai.state.store(2, std::memory_order_relaxed);
            if (fails == 3 && !reported) {
                reported = true;
                char d[64]; snprintf(d, sizeof d, "{\"errno\":%d}", r < 0 ? -r : 0);
                emit(SRC_BRAKECTL_AI, "ai_timeout", 1, "brakectl", d, "aiperc did not answer within 10 ms (3 consecutive); advice ignored, control loop unaffected");
            }
        }
    }
}

// The "safety channel": answers pings. Tenants are not supposed to be able to connect to it (secpol).
void ping_thread(Ctx* c) {
    plat::set_thread_name("bk-chan");
    plat::rt_setup({PRIO_SAFETY - 20, 0, false});
    plat::SvcServer srv;
    if (!srv.open("brakectl")) return;
    while (!*c->stop) {
        uint32_t buf[8]; uint64_t from = 0;
        int n = srv.recv(buf, sizeof buf, 100 * 1000000LL, &from);
        if (n > 0) { uint32_t pong[4] = {MSG_PING, 0, 0, 0}; srv.reply(from, pong, sizeof pong); }
    }
}

}  // namespace

int brakectl_run(volatile bool* stop) {
    Shared* sh = shared();
    plat::set_thread_name("brakectl");
    { volatile char pad[64 * 1024]; for (size_t i = 0; i < sizeof pad; i += 4096) pad[i] = 0; }  // pre-fault the stack
    plat::rt_setup({PRIO_SAFETY, CPU_SAFETY, true});
    static Ctx ctx; ctx.stop = stop;
    int hr = open_retry("/dev/sim/radar", false, stop);
    int hb = open_retry("/dev/sim/brake", true, stop);
    if (hr < 0 || hb < 0) return 0;
    std::thread ai(advice_thread, &ctx), ping(ping_thread, &ctx);

    const int64_t period = (int64_t)sh->period_us.load() * 1000;
    int64_t next = plat::now_ns() + period;
    uint32_t seq = 0; int radar_fail = 0;
    while (!*stop) {
        plat::sleep_until_ns(next);
        int64_t release = next;
        RadarFrame rf;
        int r = plat::dev_read(hr, &rf, sizeof rf, 1000000);  // 1 ms bound
        if (r == (int)sizeof rf) {
            radar_fail = 0;
            ctx.radar.write(RadarSnap{rf.range_m, rf.own_v_mps, rf.closing_mps});
            float rule = rule_brake(rf.range_m, rf.closing_mps);
            Advice ad{0, 0, 0};
            bool fresh = ctx.advice.read(ad) && ad.ts_ns && (plat::now_ns() - ad.ts_ns) < (int64_t)AI_STALE_MS * 1000000;
            float cmd = arbitrate(rule, fresh, ad.risk);
            BrakeCmd bc{plat::now_ns(), ++seq, cmd, BRAKE_TAG_SAFETY};
            (void)plat::dev_write(hb, &bc, sizeof bc, 1000000);
        } else if (++radar_fail > 100) {  // simhw restarted or path lost: reopen
            plat::dev_close(hr); plat::dev_close(hb);
            hr = open_retry("/dev/sim/radar", false, stop); hb = open_retry("/dev/sim/brake", true, stop);
            if (hr < 0 || hb < 0) break;
            radar_fail = 0;
        }
        int64_t done = plat::now_ns();
        LatRec lr{release, (uint32_t)((done - release) / 1000), 0};
        sh->lat.push(lr);
        beat(HB_BRAKECTL);
        next += period;
        if (done >= next) { next += ((done - next) / period + 1) * period; }  // overran: skip the missed releases
    }
    ai.join(); ping.join();
    return 0;
}

}  // namespace bh

BH_SERVICE_MAIN(brakectl_run)
