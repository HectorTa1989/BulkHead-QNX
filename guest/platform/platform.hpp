// SPDX-License-Identifier: Apache-2.0
// Platform abstraction. Two implementations: plat_qnx.cpp (QNX Neutrino 8.0: resource managers, message passing,
// TimerTimeout, runmask, SCHED_SPORADIC, secpol types) and plat_linux.cpp (Linux REFERENCE build used for host-tool
// development and logic tests; it is NOT QNX and proves nothing about QNX).
#pragma once
#include <sys/types.h>

#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace bh::plat {

const char* platform_name();  // "qnx" | "linux-ref"
int64_t now_ns();             // CLOCK_MONOTONIC
void sleep_until_ns(int64_t abs_ns);
void set_thread_name(const char* n);
const char* run_dir();        // $BULKHEAD_RUN or a default; holds sockets/data on Linux, data dir on QNX

struct RtSpec { int prio; int cpu; bool lock_mem; };
// Best effort. Returns a bitmask of what failed (0 = all applied): 1 priority, 2 cpu mask, 4 mlockall.
int rt_setup(const RtSpec& s);
// Raises/lowers the calling thread's priority; returns 0 or -errno. Used by the CPU-hog attack: a tenant is
// expected to be DENIED priorities above its cap (QNX: type/abilities; Linux ref: not enforced).
int set_thread_prio(int prio);
// aiperc: apply a CPU budget (percent of a 10 ms period) to the calling thread. QNX: SCHED_SPORADIC. Linux ref: emulated
// by the caller sleeping (see aiperc.cpp), this returns false there.
bool set_budget_pct(int pct);

// ---- hardware-like device server (simhw) ----
struct DevOps {
    std::function<int(int idx, void* out, size_t cap)> read;                    // bytes or -errno
    std::function<int(int idx, const void* in, size_t n, int client_pid)> write;  // bytes accepted or -errno
};
// Serves `paths` until *stop. QNX: resmgr_attach + iofunc. Linux ref: Unix sockets under run_dir()/dev/sim.
// Returns 0 or -errno (e.g. -EPERM if the attach is denied).
int dev_serve(const std::vector<std::string>& paths, const DevOps& ops, const volatile bool* stop);
int dev_open(const char* path, bool writable);                          // handle >= 0 or -errno
int dev_read(int h, void* buf, size_t n, int64_t timeout_ns);          // bytes or -errno (-ETIMEDOUT)
int dev_write(int h, const void* buf, size_t n, int64_t timeout_ns);
void dev_close(int h);
// What an attacker needs: try to claim a device path as a server (F07). Returns 0 if it succeeded (NOT blocked) or -errno.
int dev_try_attach(const char* path);

// ---- message passing ----
class SvcServer {
public:
    ~SvcServer() { close(); }
    bool open(const char* name);                                  // QNX: ChannelCreate + registry; Linux: Unix seqpacket socket
    int recv(void* buf, size_t cap, int64_t timeout_ns, uint64_t* from);  // bytes, 0 = timeout/pulse, or -errno
    bool reply(uint64_t from, const void* buf, size_t n);
    void close();
private:
    int chid_ = -1, fd_ = -1;
    std::vector<int> clients_;  // linux only
};
class SvcClient {
public:
    ~SvcClient() { close(); }
    // Time-bounded request/reply. Returns reply bytes or -errno; -ETIMEDOUT when the server did not answer in time.
    int call(const char* name, const void* req, size_t rn, void* resp, size_t cap, int64_t timeout_ns);
    void close();
private:
    int coid_ = -1, lpid_ = 0, lchid_ = 0;  // lpid_/lchid_: QNX registry entry the connection was made to
    uint64_t stamp_ = 0;  // Linux reference: identity of the server socket the connection was made to
    std::string name_;
};

// ---- processes ----
struct SpawnLimits { size_t as_bytes = 0; int nproc = 0; };
// Starts a child. `secpol_type` (nullable) is the QNX security type to run under; ignored on Linux. Returns pid or -errno.
pid_t spawn(const char* path, const std::vector<std::string>& args, const char* secpol_type, const SpawnLimits& lim,
            int stdout_fd = -1);

}  // namespace bh::plat
