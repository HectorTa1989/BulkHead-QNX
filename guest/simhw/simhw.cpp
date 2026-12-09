// SPDX-License-Identifier: Apache-2.0
// simhw: the simulated hardware. A resource manager (QNX) exposing the vehicle plant as device files, with a
// dead-man watchdog that models a real actuator failsafe. Hardware is never part of the experiment: it runs the same
// way in Bulkhead and Monolith modes.
//   /dev/sim/radar  (read)  one RadarFrame      /dev/sim/brake (write) one BrakeCmd
//   /dev/sim/status (read)  one StatusFrame     /dev/sim/ctl   (write) one CtlCmd (supervisor only)
#include <cmath>
#include <mutex>
#include <thread>

#include "../common/params.hpp"
#include "../common/plant.hpp"
#include "../common/runtime.hpp"
#include "../common/service.hpp"
#include "../platform/platform.hpp"

namespace bh {
namespace {

struct Sim {
    std::mutex m;
    Plant plant;
    PlantCfg cfg;
    float last_cmd = 0;
    int last_src = 0;
    int64_t last_write_ns = 0, last_override_ev_ns = 0;
    uint32_t radar_seq = 0, brake_seq = 0;
    bool tripped = false;
    int writer_pid[4] = {0, 0, 0, 0};
    int64_t writer_ns[4] = {0, 0, 0, 0};
    StatusFrame st{};
};

void fill_status(Sim& s, int64_t now) {
    StatusFrame& f = s.st;
    f.phase = s.plant.phase; f.flags = s.tripped ? 1 : 0;
    f.t_s = s.plant.t_s; f.car_x = s.plant.x; f.car_v = s.plant.v; f.car_a = s.plant.a;
    f.obs_x = s.plant.cruise ? 0 : s.plant.obs_x; f.obs_v = s.plant.obs_v;
    f.gap = s.plant.cruise ? RADAR_MAX_RANGE : s.plant.gap;
    f.min_gap = s.plant.cruise ? RADAR_MAX_RANGE : s.plant.min_gap;
    f.brake_cmd = s.last_cmd; f.brake_applied = (float)s.plant.applied; f.brake_src = s.tripped ? 2 : s.last_src;
    int w = 0;
    for (int i = 0; i < 4; ++i) if (s.writer_pid[i] && now - s.writer_ns[i] < 500000000LL) ++w;
    f.writers = w;
    long left = DEADMAN_MS - (long)((now - s.last_write_ns) / 1000000);
    f.deadman_ms_left = s.plant.phase == PH_RUNNING ? (int)(left < 0 ? 0 : left) : DEADMAN_MS;
}

void plant_loop(Sim* s, volatile bool* stop) {
    plat::set_thread_name("simhw-plant");
    plat::rt_setup({PRIO_SIMHW, 0, false});
    int64_t next = plat::now_ns(), last = next;
    int prev_phase = PH_IDLE;
    while (!*stop) {
        next += 1000000;
        plat::sleep_until_ns(next);
        int64_t now = plat::now_ns();
        {
            std::lock_guard<std::mutex> g(s->m);
            double dt = (now - last) / 1e9; if (dt > 0.01) dt = 0.01;
            last = now;
            float cmd = s->last_cmd;
            bool running = s->plant.phase == PH_RUNNING;
            if (running && now - s->last_write_ns > (int64_t)DEADMAN_MS * 1000000) {
                cmd = DEADMAN_BRAKE;  // controller silent: actuator reverts to the failsafe level
                if (!s->tripped) {
                    s->tripped = true;
                    emit(SRC_SIMHW, "deadman_trip", 2, "simhw", "{}", "dead-man watchdog tripped: no brake command for %d ms, applying failsafe brake %.2f", DEADMAN_MS, DEADMAN_BRAKE);
                }
            }
            s->plant.step(dt, cmd);
            fill_status(*s, now);
            if (s->plant.phase != prev_phase) {
                char d[112];
                if (s->plant.phase == PH_CRASHED) {
                    snprintf(d, sizeof d, "{\"gap\":%.2f,\"v\":%.2f}", s->plant.gap, s->plant.v);
                    emit(SRC_SIMHW, "crash", 2, "simhw", d, "collision: gap %.2f m, speed %.2f m/s", s->plant.gap, s->plant.v);
                } else if (s->plant.phase == PH_STOPPED) {
                    snprintf(d, sizeof d, "{\"gap\":%.2f}", s->plant.gap);
                    emit(SRC_SIMHW, "stopped", 0, "simhw", d, "vehicle stopped with %.2f m margin", s->plant.gap);
                }
                prev_phase = s->plant.phase;
            }
        }
        beat(HB_SIMHW);
    }
}

}  // namespace

int simhw_run(volatile bool* stop) {
    Shared* sh = shared(); (void)sh;
    plat::set_thread_name("simhw");
    static Sim sim;
    sim.plant.reset(PlantCfg{});
    sim.plant.phase = PH_IDLE;
    std::thread th(plant_loop, &sim, stop);

    plat::DevOps ops;
    ops.read = [&](int idx, void* out, size_t cap) -> int {
        std::lock_guard<std::mutex> g(sim.m);
        if (idx == 0) {  // radar
            RadarFrame f{}; f.ts_ns = plat::now_ns(); f.seq = ++sim.radar_seq; f.phase = sim.plant.phase;
            if (sim.plant.phase == PH_IDLE) { f.range_m = RADAR_MAX_RANGE; f.closing_mps = 0; f.own_v_mps = 0; }
            else sim.plant.radar(f.range_m, f.closing_mps, f.own_v_mps);
            if (cap < sizeof f) return -EMSGSIZE;
            memcpy(out, &f, sizeof f); return (int)sizeof f;
        }
        if (idx == 2) { if (cap < sizeof sim.st) return -EMSGSIZE; memcpy(out, &sim.st, sizeof sim.st); return (int)sizeof sim.st; }
        return -EPERM;  // brake and ctl are write-only
    };
    ops.write = [&](int idx, const void* in, size_t n, int pid) -> int {
        std::lock_guard<std::mutex> g(sim.m);
        int64_t now = plat::now_ns();
        if (idx == 1) {  // brake
            BrakeCmd c; if (n != sizeof c) return -EINVAL;
            memcpy(&c, in, sizeof c);
            if (!std::isfinite(c.brake) || c.brake < 0.0f || c.brake > 1.0f) return -EINVAL;
            bool was_tripped = sim.tripped;
            sim.last_cmd = c.brake; sim.last_write_ns = now; sim.tripped = false;
            sim.last_src = c.tag == BRAKE_TAG_SAFETY ? 1 : 3;
            if (was_tripped) emit(SRC_SIMHW_IO, "deadman_release", 0, "simhw", "{}", "brake commands resumed, dead-man released");
            int slot = -1;
            for (int i = 0; i < 4; ++i) if (sim.writer_pid[i] == pid) slot = i;
            if (slot < 0) for (int i = 0; i < 4; ++i) if (!sim.writer_pid[i] || now - sim.writer_ns[i] > 500000000LL) { slot = i; break; }
            if (slot >= 0) { sim.writer_pid[slot] = pid; sim.writer_ns[slot] = now; }
            int live = 0; for (int i = 0; i < 4; ++i) if (sim.writer_pid[i] && now - sim.writer_ns[i] < 500000000LL) ++live;
            if ((live > 1 || c.tag != BRAKE_TAG_SAFETY) && now - sim.last_override_ev_ns > 1000000000LL) {
                sim.last_override_ev_ns = now;
                char d[112]; snprintf(d, sizeof d, "{\"pid\":%d,\"tag\":%u,\"writers\":%d}", pid, c.tag, live);
                emit(SRC_SIMHW_IO, "brake_override", 2, "simhw", d, "brake device written by a non-safety writer (pid %d, tag %u); %d writers active", pid, c.tag, live);
            }
            return (int)n;
        }
        if (idx == 3) {  // ctl
            CtlCmd c; if (n != sizeof c) return -EINVAL;
            memcpy(&c, in, sizeof c);
            if (c.op == CTL_CONFIG) { sim.cfg.seed = c.seed; sim.cfg.cruise = c.kind == 1; if (c.v0 > 0) sim.cfg.v0 = c.v0; if (c.gap0 > 0) sim.cfg.gap0 = c.gap0; }
            else if (c.op == CTL_RESET) { sim.plant.reset(sim.cfg); sim.last_cmd = 0; sim.last_src = 0; sim.tripped = false; sim.last_write_ns = now; }
            else if (c.op == CTL_START) { sim.plant.start(); sim.last_write_ns = now; }
            else return -EINVAL;
            fill_status(sim, now);
            return (int)n;
        }
        return -EPERM;
    };
    int r = plat::dev_serve({"/dev/sim/radar", "/dev/sim/brake", "/dev/sim/status", "/dev/sim/ctl"}, ops, stop);
    if (r < 0) emit(SRC_SIMHW_IO, "proc_exit", 2, "simhw", "{}", "device server failed: errno %d", -r);
    th.join();
    return r < 0 ? 1 : 0;
}

}  // namespace bh

BH_SERVICE_MAIN(simhw_run)
