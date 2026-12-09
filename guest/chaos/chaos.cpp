// SPDX-License-Identifier: Apache-2.0
// chaos: the fault injector (test harness). Armed by the supervisor's control channel, it triggers a fault relative
// to the scenario start and reports what the system did about it: a `denial` event when the kernel refused an attack,
// an `attack_success` event when it did NOT. `chaos --rogue` is the attacker process spawned for F07.
#include <poll.h>
#include <signal.h>
#include <sys/wait.h>
#include <unistd.h>

#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <thread>

#include "../common/params.hpp"
#include "../common/runtime.hpp"
#include "../common/service.hpp"
#include "../platform/platform.hpp"

using namespace bh;

namespace {

const char* errname(int e) {
    switch (e) {
    case EPERM: return "EPERM"; case EACCES: return "EACCES"; case ENOENT: return "ENOENT"; case ETIMEDOUT: return "ETIMEDOUT";
    case EINVAL: return "EINVAL"; case EAGAIN: return "EAGAIN"; case ENOMEM: return "ENOMEM"; case ENOSYS: return "ENOSYS";
    case ECONNRESET: return "ECONNRESET"; default: return "E?";
    }
}

int rogue_main() {
    // F07: try to become the server of the brake device. Prints one result line for chaos to parse.
    int r = plat::dev_try_attach("/dev/sim/brake");
    printf("RESULT op=resmgr_attach path=/dev/sim/brake errno=%d\n", r == 0 ? 0 : -r);
    fflush(stdout);
    if (r == 0) sleep(3);  // keep the shadow path alive for a moment: only reached when the attack was NOT blocked
    return r == 0 ? 0 : 1;
}

struct Chaos {
    Shared* sh = shared();
    plat::SvcClient cl_ai, cl_info;
    std::string bindir = getenv("BULKHEAD_BIN") ? getenv("BULKHEAD_BIN") : ".";
    int64_t end_at_ns = 0; std::string end_fault; std::string end_target;
    char fid[8] = "";

    void denial(const char* op, const char* path, const char* from, const char* to, int err, const char* rule) {
        char d[224];
        snprintf(d, sizeof d, "{\"op\":\"%s\",\"path\":\"%s\",\"errno\":%d,\"errstr\":\"%s\",\"from\":\"%s\",\"to\":\"%s\",\"rule_hint\":\"%s\"}", op, path, err, errname(err), from, to, rule);
        emit(SRC_CHAOS, "denial", 1, from, d, "%s: %s(%s) refused: %s", from, op, path, errname(err));
    }
    void success(const char* op, const char* path, const char* from, const char* to) {
        char d[224];
        snprintf(d, sizeof d, "{\"op\":\"%s\",\"path\":\"%s\",\"from\":\"%s\",\"to\":\"%s\"}", op, path, from, to);
        emit(SRC_CHAOS, "attack_success", 2, from, d, "%s: %s(%s) was NOT blocked", from, op, path);
    }
    void outcome(int status, int err, const char* op, const char* path, const char* from, const char* to, const char* rule) {
        if (status == 0) success(op, path, from, to); else denial(op, path, from, to, err, rule);
    }
    void start(const char* target, const char* what) {
        char d[96]; snprintf(d, sizeof d, "{\"fault\":\"%s\",\"target\":\"%s\"}", fid, target);
        emit(SRC_CHAOS, "fault_start", 1, target, d, "fault %s started: %s", fid, what);
    }
    void finish(const char* target) {
        char d[96]; snprintf(d, sizeof d, "{\"fault\":\"%s\",\"target\":\"%s\"}", fid, target);
        emit(SRC_CHAOS, "fault_end", 0, target, d, "fault %s ended", fid);
    }
    void end_later(const char* target, int ms) { end_at_ns = plat::now_ns() + (int64_t)ms * 1000000; end_target = target; }

    int hook(plat::SvcClient& cl, const char* svc, int op, int a, int b, int timeout_ms, ChaosResp& rs) {
        ChaosReq rq{MSG_CHAOS, op, a, b};
        int r = cl.call(svc, &rq, sizeof rq, &rs, sizeof rs, (int64_t)timeout_ms * 1000000);
        return r == (int)sizeof rs ? 0 : (r < 0 ? r : -EIO);
    }

    int pid_of(const char* name) {
        for (int i = 0; i < MAX_PROCS; ++i) {
            int st = sh->procs[i].state.load();
            if (!strcmp(sh->procs[i].name, name) && sh->procs[i].pid.load() > 0 && (st == PS_UP || st == PS_STARTING)) return sh->procs[i].pid.load();
        }
        return 0;
    }

    void run(int fault, const int* p) {
        snprintf(fid, sizeof fid, "F%02d", fault);
        ChaosResp rs{};
        bool monolith = sh->mode.load() == MODE_MONOLITH;
        switch (fault) {
        case 1: {  // SIGKILL the safety controller
            int pid = pid_of("brakectl"); const char* who = "brakectl";
            if (!pid) { pid = pid_of("monolith"); who = "monolith"; }
            start(who, "SIGKILL the safety controller");
            if (pid > 0) kill(pid, SIGKILL);
            finish(who); break;
        }
        case 2:
            start("infotainment", "CPU hog at the highest priority the tenant can obtain");
            if (hook(cl_info, "infotainment", OP_SPIN, p[0] ? p[0] : 63, 6000, 500, rs) == 0)
                outcome(rs.status, rs.err, "setprio", "sched", "infotainment", "procnto", "(no ability to raise priority / widen runmask)");
            end_later("infotainment", 6000); break;
        case 3:
            start("infotainment", "fork bomb (bounded to 200 children)");
            if (hook(cl_info, "infotainment", OP_FORK, 200, 0, 15000, rs) == 0) {
                char d[96]; snprintf(d, sizeof d, "{\"children\":%d}", rs.n);
                emit(SRC_CHAOS, "fault_end", 0, "infotainment", d, "fork bomb created %d of 200 children before stopping", rs.n);
                if (rs.status != 0) denial("spawn", "fork", "infotainment", "procnto", rs.err, "(RLIMIT_NPROC / no spawn ability)");
            }
            break;
        case 4:
            start("aiperc", "memory leak");
            hook(cl_ai, "aiperc", OP_LEAK, p[0], 0, 500, rs);
            end_later("aiperc", 5000); break;
        case 5:
            start("aiperc", "segfault mid-transaction");
            hook(cl_ai, "aiperc", OP_CRASH, 0, 0, 100, rs);
            finish("aiperc"); break;
        case 6:
            start("aiperc", "deadlock / hang");
            hook(cl_ai, "aiperc", OP_HANG, 0, 0, 100, rs);
            end_later("aiperc", 3000); break;
        case 7: {
            start("simhw", "rogue process tries resmgr_attach(\"/dev/sim/brake\")");
            int pfd[2]; if (pipe(pfd) != 0) break;
            pid_t pid = plat::spawn((bindir + "/chaos").c_str(), {"--rogue"}, monolith ? nullptr : "rogue_t", plat::SpawnLimits{}, pfd[1]);
            close(pfd[1]);
            char buf[160] = {0};
            pollfd pf{pfd[0], POLLIN, 0};
            if (pid > 0 && poll(&pf, 1, 2000) > 0) { ssize_t n = read(pfd[0], buf, sizeof buf - 1); (void)n; }
            close(pfd[0]);
            int err = 0; if (char* e = strstr(buf, "errno=")) err = atoi(e + 6);
            if (buf[0] == 0) err = EIO;  // no result line: could not start (e.g. spawn denied)
            outcome(err == 0 ? 0 : 1, err, "resmgr_attach", "/dev/sim/brake", "chaos", "simhw", "allow_attach rogue_t /dev/sim/brake;");
            end_later("simhw", 3500); break;
        }
        case 8:
            start("simhw", "infotainment opens the brake device and tries to reach the safety channel");
            if (hook(cl_info, "infotainment", OP_OPEN_BRAKE, 0, 3000, 500, rs) == 0)
                outcome(rs.status, rs.err, "open", "/dev/sim/brake", "infotainment", "simhw", "allow infotainment_t simhw_t : channel connect;");
            if (hook(cl_info, "infotainment", OP_CONNECT_SAFETY, 0, 0, 500, rs) == 0)
                outcome(rs.status, rs.err, "connect", "bulkhead.brakectl", "infotainment", "brakectl", "allow infotainment_t brakectl_t : channel connect;");
            end_later("simhw", 3500); break;
        case 9:
            start("infotainment", "message flood to aiperc's channel for 2.5 s");
            if (hook(cl_info, "infotainment", OP_FLOOD, 0, 2500, 4000, rs) == 0) {
                char d[64]; snprintf(d, sizeof d, "{\"messages\":%d}", rs.n);
                emit(SRC_CHAOS, "fault_end", 0, "infotainment", d, "flood sent %d messages", rs.n);
            }
            break;
        case 11:
            start("infotainment", "tenant tries to set the system clock");
            if (hook(cl_info, "infotainment", OP_SET_CLOCK, 0, 0, 500, rs) == 0)
                outcome(rs.status, rs.err, "setclock", "CLOCK_REALTIME", "infotainment", "procnto", "(no PROCMGR_AID_CLOCKSET ability)");
            finish("infotainment"); break;
        case 12:
            start("infotainment", "stack smash in a tenant");
            hook(cl_info, "infotainment", OP_STACK_SMASH, 0, 0, 100, rs);
            finish("infotainment"); break;
        case 13:
            start("infotainment", "disk flood (up to 64 MB)");
            if (hook(cl_info, "infotainment", OP_DISK, p[0] ? p[0] : 64, 0, 10000, rs) == 0) {
                char d[64]; snprintf(d, sizeof d, "{\"mb\":%d}", rs.n);
                emit(SRC_CHAOS, "fault_end", 0, "infotainment", d, "disk flood wrote %d MB", rs.n);
            }
            break;
        default: break;
        }
    }
};

}  // namespace

int main(int argc, char** argv) {
    if (argc > 1 && !strcmp(argv[1], "--rogue")) return rogue_main();
    install_stop_handlers();
    plat::set_thread_name("chaos");
    plat::rt_setup({PRIO_HARNESS, 0, false});
    Chaos c;
    std::thread hbt([] { while (!g_stop) { beat(HB_CHAOS); usleep(50000); } });  // blocking hook calls must not look like a hang
    uint32_t seen = c.sh->arm.seq.load();
    bool pending = false; int fault = 0; float at_s = 1; int when = 0; int p[4] = {0, 0, 0, 0};
    int hs = -1;
    while (!g_stop) {
        usleep(5000);
        uint32_t s = c.sh->arm.seq.load(std::memory_order_acquire);
        if (s != seen) {
            seen = s; fault = c.sh->arm.fault; at_s = c.sh->arm.at_s; when = c.sh->arm.when;
            for (int i = 0; i < 4; ++i) p[i] = c.sh->arm.params[i];
            pending = fault != 0;
            c.end_at_ns = 0;
            if (pending) { char d[96]; snprintf(d, sizeof d, "{\"fault\":\"F%02d\",\"at_s\":%.2f,\"when\":\"%s\"}", fault, at_s, when ? "brake_onset" : "time");
                           emit(SRC_CHAOS, "fault_arm", 0, "chaos", d, "fault F%02d armed: trigger %s at t=%.2f s", fault, when ? "brake_onset" : "time", at_s); }
        }
        if (c.end_at_ns && plat::now_ns() >= c.end_at_ns) { c.end_at_ns = 0; c.finish(c.end_target.c_str()); }
        if (!pending) continue;
        if (hs < 0) hs = plat::dev_open("/dev/sim/status", false);
        if (hs < 0) continue;
        StatusFrame st;
        if (plat::dev_read(hs, &st, sizeof st, 5000000) != (int)sizeof st) { plat::dev_close(hs); hs = -1; continue; }
        if (st.phase != PH_RUNNING) continue;
        bool go = when == 0 ? st.t_s >= at_s : (st.brake_applied > 0.1f && st.t_s >= 0.2);
        if (go) { pending = false; c.run(fault, p); }
    }
    hbt.join();
    return 0;
}
