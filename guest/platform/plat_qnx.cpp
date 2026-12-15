// SPDX-License-Identifier: Apache-2.0
// QNX Neutrino 8.0 platform layer.
//
// STATUS: written WITHOUT access to a QNX SDP, so it has never been compiled or run. Every QNX call below is
// annotated with the spike (docs/SPIKES.md, V1..V10) that must confirm it. Build with scripts/build-qnx.sh from
// your own SDP; expect to fix small API mismatches on Day 0.
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <string.h>
#include <sys/dispatch.h>
#include <sys/iofunc.h>
#include <sys/mman.h>
#include <sys/neutrino.h>
#include <sys/procmgr.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include <cstdlib>
#include <string>
#include <vector>

#include "../common/params.hpp"
#include "../common/runtime.hpp"
#include "platform.hpp"

namespace bh::plat {

const char* platform_name() { return "qnx"; }
int64_t now_ns() { timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts); return (int64_t)ts.tv_sec * 1000000000LL + ts.tv_nsec; }
void sleep_until_ns(int64_t t) {
    timespec ts{(time_t)(t / 1000000000LL), (long)(t % 1000000000LL)};
    while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, nullptr) == EINTR) {}
}
void set_thread_name(const char* n) { pthread_setname_np(pthread_self(), n); }
const char* run_dir() { const char* d = getenv("BULKHEAD_RUN"); return d && *d ? d : "/data/bulkhead"; }

// V3 + V5: priority, runmask, mlockall. Returns a bitmask of what failed.
int rt_setup(const RtSpec& s) {
    int failed = 0;
    if (s.cpu >= 0) {
        // Runmask: bit n set = thread may run on cpu n. The safety loop owns cpu 3; everything else is kept off it.
        uintptr_t mask = (s.cpu >= CPU_SAFETY) ? (1u << s.cpu) : (0xFFu & ~(1u << CPU_SAFETY));
        if (ThreadCtl(_NTO_TCTL_RUNMASK, (void*)mask) == -1) failed |= 2;
    }
    if (s.prio > 0) {
        sched_param sp{}; sp.sched_priority = s.prio;
        if (pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp) != 0) failed |= 1;
    }
    if (s.lock_mem && mlockall(MCL_CURRENT | MCL_FUTURE) != 0) failed |= 4;
    return failed;
}
int set_thread_prio(int prio) {
    // An attacker first tries to widen its runmask to every cpu (including the safety cpu), then to raise its priority.
    // Expected under secpol/abilities: at least one of the two is refused (V3, V5).
    (void)ThreadCtl(_NTO_TCTL_RUNMASK, (void*)(uintptr_t)0xFF);
    sched_param sp{}; sp.sched_priority = prio;
    int r = pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);
    return r == 0 ? 0 : -r;  // expectation for tenants: EPERM above the cap (V3)
}

// V4: SCHED_SPORADIC budget. Field semantics per the sched_param documentation; confirm budget/period constraints on Day 0.
bool set_budget_pct(int pct) {
    sched_param sp{};
    if (pct >= 100) { sp.sched_priority = PRIO_AI; return pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp) == 0; }
    const long period_ns = 10 * 1000 * 1000;  // 10 ms replenishment period
    long budget_ns = period_ns / 100 * (pct < 1 ? 1 : pct);
    sp.sched_priority = PRIO_AI;
    sp.sched_ss_low_priority = PRIO_AI_LOW;
    sp.sched_ss_max_repl = 4;
    sp.sched_ss_repl_period.tv_sec = 0; sp.sched_ss_repl_period.tv_nsec = period_ns;
    sp.sched_ss_init_budget.tv_sec = 0; sp.sched_ss_init_budget.tv_nsec = budget_ns;
    return pthread_setschedparam(pthread_self(), SCHED_SPORADIC, &sp) == 0;
}

// ---------------- resource manager: /dev/sim/* ----------------
}  // namespace bh::plat

// Attribute extended with the path index; `base` must stay the first member so ocb->attr can be cast back.
struct DevAttrT { iofunc_attr_t base; int idx; };
namespace {
const bh::plat::DevOps* g_ops = nullptr;

int io_read(resmgr_context_t* ctp, io_read_t* msg, void* handle) {
    auto* ocb = static_cast<iofunc_ocb_t*>(handle);
    int st = iofunc_read_verify(ctp, msg, ocb, nullptr);
    if (st != EOK) return st;
    if ((msg->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE) return ENOSYS;
    static unsigned char buf[256];  // single-threaded dispatch loop: one request at a time
    int idx = ((DevAttrT*)ocb->attr)->idx;
    int n = g_ops->read(idx, buf, sizeof buf);
    if (n < 0) return -n;
    size_t nb = (size_t)n < msg->i.nbytes ? (size_t)n : msg->i.nbytes;
    _IO_SET_READ_NBYTES(ctp, (int)nb);
    SETIOV(ctp->iov, buf, nb);
    return _RESMGR_NPARTS(1);
}

int io_write(resmgr_context_t* ctp, io_write_t* msg, void* handle) {
    auto* ocb = static_cast<iofunc_ocb_t*>(handle);
    int st = iofunc_write_verify(ctp, msg, ocb, nullptr);
    if (st != EOK) return st;
    if ((msg->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE) return ENOSYS;
    unsigned char buf[128];
    size_t nb = msg->i.nbytes;
    if (nb > sizeof buf) return EMSGSIZE;
    if (resmgr_msgget(ctp, buf, (int)nb, sizeof(msg->i)) != (int)nb) return EFAULT;
    int idx = ((DevAttrT*)ocb->attr)->idx;
    int r = g_ops->write(idx, buf, nb, (int)ctp->info.pid);  // pid of the writing client, for override detection
    if (r < 0) return -r;
    _IO_SET_WRITE_NBYTES(ctp, (int)nb);
    return _RESMGR_NPARTS(0);
}
}  // namespace

namespace bh::plat {

static void init_funcs(resmgr_connect_funcs_t& cf, resmgr_io_funcs_t& io) {
    iofunc_func_init(_RESMGR_CONNECT_NFUNCS, &cf, _RESMGR_IO_NFUNCS, &io);
    io.read = io_read;
    io.write = io_write;
}

int dev_serve(const std::vector<std::string>& paths, const DevOps& ops, const volatile bool* stop) {
    g_ops = &ops;
    dispatch_t* dpp = dispatch_create();
    if (!dpp) return -errno;
    resmgr_attr_t ra; memset(&ra, 0, sizeof ra); ra.nparts_max = 1; ra.msg_max_size = 2048;
    resmgr_connect_funcs_t cf; resmgr_io_funcs_t io; init_funcs(cf, io);
    static DevAttrT attrs[8];
    for (size_t i = 0; i < paths.size() && i < 8; ++i) {
        iofunc_attr_init(&attrs[i].base, S_IFCHR | 0666, nullptr, nullptr);
        attrs[i].idx = (int)i;
        // V6: with secpol active this is where an unauthorised attach is refused (allow_attach rule).
        if (resmgr_attach(dpp, &ra, paths[i].c_str(), _FTYPE_ANY, 0, &cf, &io, &attrs[i]) == -1) return -errno;
    }
    dispatch_context_t* ctp = dispatch_context_alloc(dpp);
    if (!ctp) return -errno;
    while (!*stop) {
        timespec ts{0, 100 * 1000 * 1000};
        dispatch_timeout(dpp, &ts);  // wake periodically so *stop is honoured
        dispatch_context_t* c = dispatch_block(ctp);
        if (!c) { if (errno == ETIMEDOUT || errno == EINTR) continue; return -errno; }
        ctp = c;
        dispatch_handler(ctp);
    }
    return 0;
}

int dev_open(const char* path, bool writable) {
    int fd = open(path, writable ? O_RDWR : O_RDONLY);  // V6: EACCES/EPERM here when secpol denies the connect
    return fd < 0 ? -errno : fd;
}
static void arm_timeout(int64_t ns) {
    uint64_t t = (uint64_t)ns;
    // Bounds the NEXT blocking call (V5): send+reply states of the upcoming read/write/MsgSend.
    TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY, nullptr, &t, nullptr);
}
int dev_read(int h, void* buf, size_t n, int64_t timeout_ns) { arm_timeout(timeout_ns); ssize_t r = read(h, buf, n); return r < 0 ? -errno : (int)r; }
int dev_write(int h, const void* buf, size_t n, int64_t timeout_ns) { arm_timeout(timeout_ns); ssize_t r = write(h, buf, n); return r < 0 ? -errno : (int)r; }
void dev_close(int h) { if (h >= 0) close(h); }

// F07: a rogue process tries to become the server for the brake path. Expected: denied by secpol (no allow_attach).
int dev_try_attach(const char* path) {
    dispatch_t* dpp = dispatch_create();
    if (!dpp) return -errno;
    resmgr_attr_t ra; memset(&ra, 0, sizeof ra); ra.nparts_max = 1; ra.msg_max_size = 2048;
    resmgr_connect_funcs_t cf; resmgr_io_funcs_t io; init_funcs(cf, io);
    static DevAttrT rogue; iofunc_attr_init(&rogue.base, S_IFCHR | 0666, nullptr, nullptr); rogue.idx = 0;
    // _RESMGR_FLAG_BEFORE asks to be consulted before an existing server of the same prefix (V6: confirm semantics).
    int id = resmgr_attach(dpp, &ra, path, _FTYPE_ANY, _RESMGR_FLAG_BEFORE, &cf, &io, &rogue);
    return id == -1 ? -errno : 0;  // 0 = attach SUCCEEDED, i.e. the attack was NOT blocked
}

// ---------------- message passing: ChannelCreate + registry in shared memory ----------------
// name_attach() is deliberately not used: its channel may set _NTO_CHF_UNBLOCK, which would stop a client's
// TimerTimeout from unblocking a MsgSend to a hung server until the server replies. Plain channels avoid that (V5).
static bh::SvcEntry* registry_slot(const char* name, bool create) {
    bh::Shared* s = bh::shared();
    int freei = -1;
    for (int i = 0; i < 6; ++i) {
        if (s->svc[i].name[0] && strncmp(s->svc[i].name, name, sizeof s->svc[i].name) == 0) return &s->svc[i];
        if (!s->svc[i].name[0] && freei < 0) freei = i;
    }
    if (create && freei >= 0) { snprintf(s->svc[freei].name, sizeof s->svc[freei].name, "%s", name); return &s->svc[freei]; }
    return nullptr;
}

bool SvcServer::open(const char* name) {
    chid_ = ChannelCreate(0);
    if (chid_ == -1) { chid_ = -1; return false; }
    SvcEntry* e = registry_slot(name, true);
    if (!e) return false;
    e->chid.store(chid_); e->pid.store((int32_t)getpid());
    return true;
}
void SvcServer::close() { if (chid_ >= 0) { ChannelDestroy(chid_); chid_ = -1; } }
int SvcServer::recv(void* buf, size_t cap, int64_t timeout_ns, uint64_t* from) {
    uint64_t t = (uint64_t)timeout_ns;
    TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_RECEIVE, nullptr, &t, nullptr);
    _msg_info info;
    int rcvid = MsgReceive(chid_, buf, cap, &info);
    if (rcvid == -1) return errno == ETIMEDOUT ? 0 : -errno;
    if (rcvid == 0) return 0;  // pulse: ignored
    *from = (uint64_t)rcvid;
    return (int)info.msglen;
}
bool SvcServer::reply(uint64_t from, const void* buf, size_t n) { return MsgReply((int)from, (int)n, buf, n) != -1; }

void SvcClient::close() { if (coid_ >= 0) { ConnectDetach(coid_); coid_ = -1; } }
int SvcClient::call(const char* name, const void* req, size_t rn, void* resp, size_t cap, int64_t timeout_ns) {
    SvcEntry* e = registry_slot(name, false);
    if (!e || !e->pid.load() || !e->chid.load()) return -ENOENT;
    int pid = e->pid.load(), chid = e->chid.load();
    if (coid_ >= 0 && (pid != lpid_ || chid != lchid_)) close();  // server restarted: reconnect
    if (coid_ < 0) {
        // V6: the secpol "channel connect" rule is enforced here; denial surfaces as EPERM/EACCES.
        coid_ = ConnectAttach(0, pid, chid, _NTO_SIDE_CHANNEL, 0);
        if (coid_ == -1) { coid_ = -1; return -errno; }
        lpid_ = pid; lchid_ = chid;
    }
    arm_timeout(timeout_ns);
    int r = MsgSend(coid_, req, rn, resp, cap);
    if (r == -1) { int er = errno; if (er != ETIMEDOUT) close(); return -er; }
    return r;  // the server replies with status = number of reply bytes
}

// ---------------- processes ----------------
// V6/V7: tenants are started under a secpol type with `on -T <type>`. Open question for Day 0: whether `on` execs the
// program in place (pid stays) or forks and waits. The supervisor copes with both: it tracks the heartbeat pid.
pid_t spawn(const char* path, const std::vector<std::string>& args, const char* secpol_type, const SpawnLimits& lim, int stdout_fd) {
    // The stock quickstart image has no compiled secpol policy. This opt-in mode is
    // for process-isolation bring-up only; security-type tests remain unsupported.
    bool use_secpol = secpol_type && *secpol_type && !getenv("BULKHEAD_NO_SECPOL");
    pid_t pid = fork();
    if (pid < 0) return -errno;
    if (pid == 0) {
        signal(SIGPIPE, SIG_DFL);
        if (lim.as_bytes) { rlimit rl{lim.as_bytes, lim.as_bytes}; setrlimit(RLIMIT_AS, &rl); }
        if (lim.nproc) { rlimit rl{(rlim_t)lim.nproc, (rlim_t)lim.nproc}; setrlimit(RLIMIT_NPROC, &rl); }
        if (stdout_fd >= 0) { dup2(stdout_fd, 1); dup2(stdout_fd, 2); }
        std::vector<std::string> v;
        if (use_secpol) { v = {"on", "-T", secpol_type, path}; }
        else v = {path};
        for (auto& a : args) v.push_back(a);
        std::vector<char*> av; for (auto& s : v) av.push_back((char*)s.c_str()); av.push_back(nullptr);
        if (use_secpol) execvp("on", av.data()); else execv(path, av.data());
        _exit(127);
    }
    return pid;
}

}  // namespace bh::plat
