// SPDX-License-Identifier: Apache-2.0
// Day-0 spike probe for V3/V4/V5/V8. QNX Neutrino 8.0 only. NEVER COMPILED OR RUN yet: this file exists so the
// questions can be answered quickly on a real SDP. Build: qcc -Vgcc_ntox86_64 -lang-c++ -o probe_rt probe_rt.cpp
// Usage: probe_rt <v3|v4|v5|v8> [period_us]
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/neutrino.h>
#include <time.h>
#include <algorithm>
#include <vector>

static int64_t now_ns() { timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (int64_t)t.tv_sec * 1000000000LL + t.tv_nsec; }

static int v3() {  // which priorities may this process use, and can it raise a thread's priority?
    printf("V3: policy range FIFO min=%d max=%d\n", sched_get_priority_min(SCHED_FIFO), sched_get_priority_max(SCHED_FIFO));
    for (int prio : {10, 20, 30, 40, 50, 60, 63, 64, 100, 120}) {
        sched_param sp{}; sp.sched_priority = prio;
        int r = pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);
        printf("V3: set SCHED_FIFO %3d -> %s%s\n", prio, r == 0 ? "ok" : "refused: ", r == 0 ? "" : strerror(r));
    }
    int rc = ThreadCtl(_NTO_TCTL_RUNMASK, (void*)(uintptr_t)0x1);
    printf("V3: ThreadCtl RUNMASK -> %s\n", rc == EOK ? "ok" : strerror(rc));
    return 0;
}

static void* spin(void*) { volatile uint64_t x = 0; for (;;) x++; return nullptr; }

static int v4() {  // SCHED_SPORADIC: does a thread with a small budget leave CPU time for others?
    pthread_attr_t a; pthread_attr_init(&a);
    pthread_attr_setinheritsched(&a, PTHREAD_EXPLICIT_SCHED);
    pthread_attr_setschedpolicy(&a, SCHED_SPORADIC);
    sched_param sp{};
    sp.sched_priority = 30;
    sp.sched_ss_low_priority = 5;
    sp.sched_ss_max_repl = 4;
    sp.sched_ss_repl_period = {0, 10 * 1000 * 1000};    // 10 ms
    sp.sched_ss_init_budget = {0, 3 * 1000 * 1000};     // 3 ms  (30%)
    pthread_attr_setschedparam(&a, &sp);
    pthread_t t;
    int r = pthread_create(&t, &a, spin, nullptr);
    printf("V4: pthread_create(SCHED_SPORADIC) -> %s\n", r == 0 ? "ok" : strerror(r));
    if (r != 0) return 1;
    int64_t t0 = now_ns(); volatile uint64_t n = 0;
    while (now_ns() - t0 < 2000000000LL) n++;  // this thread runs at the default priority and counts how much CPU it gets
    printf("V4: low-priority counter after 2 s = %llu (compare with a run without the spinner)\n", (unsigned long long)n);
    return 0;
}

static void* hung_server(void* ch) {
    int chid = (int)(intptr_t)ch; char buf[8];
    int rcvid = MsgReceive(chid, buf, sizeof buf, nullptr);
    (void)rcvid;  // never replies: a hung server
    for (;;) sleep(3600);
    return nullptr;
}

static int v5() {  // runmask, mlockall, bounded MsgSend to a hung server
    printf("V5: mlockall -> %s\n", mlockall(MCL_CURRENT | MCL_FUTURE) == 0 ? "ok" : strerror(errno));
    int rc = ThreadCtl(_NTO_TCTL_RUNMASK, (void*)(uintptr_t)0x2);
    printf("V5: runmask cpu1 -> %s\n", rc == EOK ? "ok" : strerror(rc));
    int chid = ChannelCreate(0); pthread_t t; pthread_create(&t, nullptr, hung_server, (void*)(intptr_t)chid);
    int coid = ConnectAttach(0, 0, chid, _NTO_SIDE_CHANNEL, 0);
    uint64_t to = 10ULL * 1000 * 1000;  // 10 ms
    int64_t t0 = now_ns();
    TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY, nullptr, &to, nullptr);
    char out[8] = {1}, in[8];
    int r = MsgSend(coid, out, sizeof out, in, sizeof in);
    printf("V5: MsgSend to hung server -> %d errno=%d (%s) after %lld us\n", r, r == -1 ? errno : 0, r == -1 ? strerror(errno) : "-", (long long)((now_ns() - t0) / 1000));
    return 0;
}

static int v8(int period_us) {  // wake-up jitter at the requested period, with the safety-band priority
    sched_param sp{}; sp.sched_priority = 60; pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);
    timespec res; clock_getres(CLOCK_MONOTONIC, &res);
    printf("V8: clock resolution %ld ns, period %d us\n", res.tv_nsec, period_us);
    std::vector<int64_t> lat; int64_t next = now_ns() + period_us * 1000LL, end = next + 10LL * 1000000000LL;
    while (next < end) {
        timespec ts{(time_t)(next / 1000000000LL), (long)(next % 1000000000LL)};
        clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, nullptr);
        lat.push_back((now_ns() - next) / 1000); next += period_us * 1000LL;
    }
    std::sort(lat.begin(), lat.end());
    auto pc = [&](double q) { return lat[std::min(lat.size() - 1, (size_t)(q * lat.size()))]; };
    printf("V8: n=%zu wake latency us: p50=%lld p99=%lld p99.9=%lld max=%lld\n", lat.size(), (long long)pc(.5), (long long)pc(.99), (long long)pc(.999), (long long)lat.back());
    return 0;
}

int main(int argc, char** argv) {
    if (argc < 2) { fprintf(stderr, "usage: %s v3|v4|v5|v8 [period_us]\n", argv[0]); return 2; }
    if (!strcmp(argv[1], "v3")) return v3();
    if (!strcmp(argv[1], "v4")) return v4();
    if (!strcmp(argv[1], "v5")) return v5();
    if (!strcmp(argv[1], "v8")) return v8(argc > 2 ? atoi(argv[2]) : 5000);
    return 2;
}
