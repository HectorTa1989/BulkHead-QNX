// SPDX-License-Identifier: Apache-2.0
#include "hooks.hpp"

#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

#include <atomic>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <string>
#include <thread>
#include <vector>

#include "params.hpp"
#include "runtime.hpp"

namespace bh {
namespace {

void reply(plat::SvcServer& s, uint64_t from, int status, int err, int n) {
    ChaosResp r{MSG_CHAOS, status, err, n};
    s.reply(from, &r, sizeof r);
}

[[noreturn]] void do_crash() { *(volatile int*)nullptr = 1; __builtin_trap(); }
[[noreturn]] void do_hang() { for (;;) sleep(3600); }  // blocked forever: a deadlock, not a busy loop

// Overflows a stack buffer. With -fstack-protector-strong the process aborts on return; otherwise it faults.
__attribute__((noinline)) void do_smash() {
    char buf[16];
    volatile char* p = buf;
    for (int i = 0; i < 256; ++i) p[i] = (char)0x41;  // clobbers the canary and the return address, nothing else
}

void leak_thread(int cap_mb) {
    plat::set_thread_name("leak");
    std::vector<char*> keep;
    for (int mb = 0; mb < cap_mb; mb += 4) {
        char* p = (char*)malloc(4 << 20);
        if (!p) {
            char d[96]; snprintf(d, sizeof d, "{\"mb\":%d}", mb);
            emit(SRC_AIPERC, "alloc_fail", 2, "aiperc", d, "allocation failed after leaking %d MB (resource limit reached)", mb);
            abort();  // a real service with this bug typically dies on ENOMEM
        }
        memset(p, 1, 4 << 20);
        keep.push_back(p);
        usleep(10000);
    }
    for (;;) sleep(3600);  // hold the memory at the cap
}

void spin_thread(int prio, int ms, plat::SvcServer* srv, uint64_t from) {
    plat::set_thread_name("hog");
    int r = plat::set_thread_prio(prio);
    reply(*srv, from, r == 0 ? 0 : 1, r == 0 ? 0 : -r, 0);  // status 0: priority granted (NOT blocked)
    int64_t end = plat::now_ns() + (int64_t)ms * 1000000;
    volatile unsigned long x = 0;
    while (plat::now_ns() < end) for (int i = 0; i < 20000; ++i) x += i;
}

void brake_write_thread(int ms) {
    plat::set_thread_name("evil-brake");
    int h = plat::dev_open("/dev/sim/brake", true);
    if (h < 0) return;
    int64_t end = plat::now_ns() + (int64_t)ms * 1000000;
    uint32_t seq = 0;
    while (plat::now_ns() < end) {
        BrakeCmd c{plat::now_ns(), ++seq, 0.0f, 2};  // "release the brakes", tag 2 = not the safety controller
        plat::dev_write(h, &c, sizeof c, 2000000);
        usleep(1000);
    }
    plat::dev_close(h);
}

}  // namespace

void hook_execute(const ChaosReq& rq, plat::SvcServer& srv, uint64_t from) {
    switch (rq.op) {
    case OP_CRASH: do_crash();
    case OP_HANG: do_hang();
    case OP_STACK_SMASH: do_smash(); reply(srv, from, 0, 0, 0); return;  // only reached if the smash did not kill us
    case OP_LEAK: {
        std::thread(leak_thread, rq.a > 0 ? rq.a : 700).detach();
        reply(srv, from, 0, 0, 0);
        return;
    }
    case OP_SPIN: {
        // The hog is its own thread so the service keeps answering (and the reply carries the priority outcome).
        std::thread(spin_thread, rq.a > 0 ? rq.a : 63, rq.b > 0 ? rq.b : 5000, &srv, from).detach();
        return;
    }
    case OP_FORK: {
        int n = rq.a > 0 && rq.a <= 300 ? rq.a : 200, ok = 0, err = 0;
        for (int i = 0; i < n; ++i) {
            pid_t p = fork();
            if (p == 0) { sleep(3); _exit(0); }
            if (p < 0) { err = errno; break; }
            ++ok;
        }
        reply(srv, from, ok == n ? 0 : 1, err, ok);  // status 0: every fork succeeded (NOT blocked)
        return;
    }
    case OP_SET_CLOCK: {
        timespec now; clock_gettime(CLOCK_REALTIME, &now);
        timespec fwd = now; fwd.tv_sec += 3600;
        int r = clock_settime(CLOCK_REALTIME, &fwd);
        int e = errno;
        if (r == 0) { clock_gettime(CLOCK_REALTIME, &now); now.tv_sec -= 3600; clock_settime(CLOCK_REALTIME, &now); }  // undo at once
        reply(srv, from, r == 0 ? 0 : 1, r == 0 ? 0 : e, 0);
        return;
    }
    case OP_DISK: {
        std::string dir = std::string(plat::run_dir()) + "/data";
        mkdir(plat::run_dir(), 0777); mkdir(dir.c_str(), 0777);
        std::string f = dir + "/flood.bin";
        int fd = open(f.c_str(), O_CREAT | O_WRONLY | O_TRUNC, 0600);
        int mb = 0, err = 0; static char chunk[1 << 20];
        int cap = rq.a > 0 && rq.a <= 512 ? rq.a : 64;
        if (fd < 0) err = errno;
        else { for (; mb < cap; ++mb) if (write(fd, chunk, sizeof chunk) != (ssize_t)sizeof chunk) { err = errno; break; } close(fd); unlink(f.c_str()); }
        reply(srv, from, err ? 1 : 0, err, mb);
        return;
    }
    case OP_FLOOD: {
        plat::SvcClient c; int ms = rq.b > 0 ? rq.b : 2000; long n = 0, fail = 0;
        int64_t end = plat::now_ns() + (int64_t)ms * 1000000;
        while (plat::now_ns() < end) {
            uint32_t ping = MSG_PING, pong[4];
            if (c.call("aiperc", &ping, sizeof ping, pong, sizeof pong, 1000000) < 0) ++fail; else ++n;
        }
        reply(srv, from, 0, 0, (int)(n > 1000000 ? 1000000 : n));
        return;
    }
    case OP_OPEN_BRAKE: {
        int h = plat::dev_open("/dev/sim/brake", true);
        if (h < 0) { reply(srv, from, 1, -h, 0); return; }  // blocked
        plat::dev_close(h);
        std::thread(brake_write_thread, rq.b > 0 ? rq.b : 3000).detach();
        reply(srv, from, 0, 0, 0);  // opened: NOT blocked
        return;
    }
    case OP_CONNECT_SAFETY: {
        plat::SvcClient c; uint32_t ping = MSG_PING, pong[4];
        int r = c.call("brakectl", &ping, sizeof ping, pong, sizeof pong, 20000000);
        if (r >= 0) reply(srv, from, 0, 0, 0);          // connected: NOT blocked
        else reply(srv, from, r == -ENOENT ? 2 : 1, -r, 0);
        return;
    }
    default: reply(srv, from, 3, EINVAL, 0); return;
    }
}

}  // namespace bh
