// SPDX-License-Identifier: Apache-2.0
// Linux REFERENCE platform layer. Lets the whole stack (supervisor, services, telemetry, host tools) run on any Linux
// host for development and logic tests. It is NOT QNX: no resource managers, no secpol, no sporadic scheduling.
// Anything that depends on those is reported "unsupported" by the Gauntlet on this platform.
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <map>

#include "platform.hpp"

namespace bh::plat {

const char* platform_name() { return "linux-ref"; }
int64_t now_ns() { timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts); return (int64_t)ts.tv_sec * 1000000000LL + ts.tv_nsec; }
void sleep_until_ns(int64_t t) {
    timespec ts{(time_t)(t / 1000000000LL), (long)(t % 1000000000LL)};
    while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, nullptr) == EINTR) {}
}
void set_thread_name(const char* n) { pthread_setname_np(pthread_self(), n); }
const char* run_dir() { const char* d = getenv("BULKHEAD_RUN"); return d && *d ? d : "/tmp/bh-run"; }

int rt_setup(const RtSpec& s) {
    int failed = 0;
    long ncpu = sysconf(_SC_NPROCESSORS_ONLN);
    if (s.cpu >= 0 && ncpu > 1) {
        cpu_set_t set; CPU_ZERO(&set);
        // Reference build: the "safety" cpu (3) maps to the last core, everything else to the remaining cores.
        if (s.cpu >= 3) CPU_SET((int)ncpu - 1, &set);
        else for (int c = 0; c < ncpu - 1; ++c) CPU_SET(c, &set);
        if (sched_setaffinity(0, sizeof set, &set) != 0) failed |= 2;
    }
    // Real-time FIFO only when explicitly allowed: a runaway FIFO thread can freeze a small dev machine.
    const char* rt = getenv("BULKHEAD_LINUX_RT");
    if (rt && *rt == '1' && s.prio > 0) {
        sched_param sp{}; sp.sched_priority = s.prio > 50 ? 50 : s.prio;
        if (sched_setscheduler(0, SCHED_FIFO, &sp) != 0) failed |= 1;
    } else if (s.prio >= 50) {
        if (setpriority(PRIO_PROCESS, 0, -10) != 0) failed |= 1;
    }
    (void)s.lock_mem;  // mlockall is skipped on the reference build (RLIMIT_MEMLOCK in containers)
    return failed;
}
int set_thread_prio(int) { return -EPERM; }  // not enforced on the reference build: CPU-hog attacks are unsupported here
bool set_budget_pct(int) { return false; }

// ---------------- device server: SEQPACKET sockets, 1 request -> 1 response ----------------
static std::string path_for(const char* p) { return std::string(run_dir()) + p; }
static void mkdirs(const std::string& file) {
    for (size_t i = 1; i < file.size(); ++i) if (file[i] == '/') { std::string d = file.substr(0, i); mkdir(d.c_str(), 0777); }
}
static bool make_addr(const std::string& p, sockaddr_un& a) {
    if (p.size() >= sizeof a.sun_path) return false;
    memset(&a, 0, sizeof a); a.sun_family = AF_UNIX; memcpy(a.sun_path, p.c_str(), p.size()); return true;
}
static int listen_at(const std::string& p) {
    mkdirs(p); unlink(p.c_str());
    sockaddr_un a; if (!make_addr(p, a)) return -ENAMETOOLONG;
    int fd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0); if (fd < 0) return -errno;
    if (bind(fd, (sockaddr*)&a, sizeof a) != 0 || listen(fd, 16) != 0) { int e = errno; ::close(fd); return -e; }
    return fd;
}
static int connect_to(const std::string& p) {
    sockaddr_un a; if (!make_addr(p, a)) return -ENAMETOOLONG;
    int fd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0); if (fd < 0) return -errno;
    if (connect(fd, (sockaddr*)&a, sizeof a) != 0) { int e = errno; ::close(fd); return -e; }
    return fd;
}
static int wait_readable(int fd, int64_t timeout_ns) {
    pollfd p{fd, POLLIN, 0};
    int ms = (int)((timeout_ns + 999999) / 1000000); if (ms < 1) ms = 1;
    int r;
    do { r = poll(&p, 1, ms); } while (r < 0 && errno == EINTR);
    if (r == 0) return -ETIMEDOUT;
    return r < 0 ? -errno : 0;
}

int dev_serve(const std::vector<std::string>& paths, const DevOps& ops, const volatile bool* stop) {
    std::vector<int> lfd; std::map<int, int> client_idx;
    for (auto& p : paths) { int fd = listen_at(path_for(p.c_str())); if (fd < 0) return fd; lfd.push_back(fd); }
    while (!*stop) {
        std::vector<pollfd> pf;
        for (int fd : lfd) pf.push_back({fd, POLLIN, 0});
        for (auto& c : client_idx) pf.push_back({c.first, POLLIN, 0});
        int r = poll(pf.data(), pf.size(), 100);
        if (r <= 0) continue;
        for (size_t i = 0; i < pf.size(); ++i) {
            if (!(pf[i].revents & (POLLIN | POLLHUP))) continue;
            int fd = pf[i].fd;
            if (i < lfd.size()) { int c = accept4(fd, nullptr, nullptr, SOCK_CLOEXEC); if (c >= 0) client_idx[c] = (int)i; continue; }
            unsigned char req[256];
            ssize_t n = recv(fd, req, sizeof req, 0);
            if (n <= 0) { ::close(fd); client_idx.erase(fd); continue; }
            ucred cr{}; socklen_t cl = sizeof cr; getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &cr, &cl);
            unsigned char resp[256]; int32_t st = 0; size_t len = 4;
            if (req[0] == 'R') {
                int k = ops.read(client_idx[fd], resp + 4, sizeof resp - 4);
                if (k < 0) st = k; else len = 4 + k;
            } else if (req[0] == 'W') {
                int k = ops.write(client_idx[fd], req + 1, (size_t)n - 1, (int)cr.pid);
                st = k;
            } else st = -EINVAL;
            memcpy(resp, &st, 4);
            send(fd, resp, len, MSG_NOSIGNAL);
        }
    }
    for (int fd : lfd) ::close(fd);
    for (auto& c : client_idx) ::close(c.first);
    return 0;
}
int dev_open(const char* path, bool) { return connect_to(path_for(path)); }
static int rpc(int h, const void* req, size_t rn, unsigned char* resp, size_t cap, int64_t timeout_ns) {
    if (send(h, req, rn, MSG_NOSIGNAL) < 0) return -errno;
    int w = wait_readable(h, timeout_ns); if (w < 0) return w;
    ssize_t n = recv(h, resp, cap, 0);
    return n < 4 ? -EIO : (int)n;
}
int dev_read(int h, void* buf, size_t n, int64_t timeout_ns) {
    unsigned char req = 'R', resp[256];
    int r = rpc(h, &req, 1, resp, sizeof resp, timeout_ns); if (r < 0) return r;
    int32_t st; memcpy(&st, resp, 4); if (st < 0) return st;
    size_t k = (size_t)r - 4; if (k > n) k = n; memcpy(buf, resp + 4, k); return (int)k;
}
int dev_write(int h, const void* buf, size_t n, int64_t timeout_ns) {
    unsigned char req[256], resp[256]; if (n + 1 > sizeof req) return -EMSGSIZE;
    req[0] = 'W'; memcpy(req + 1, buf, n);
    int r = rpc(h, req, n + 1, resp, sizeof resp, timeout_ns); if (r < 0) return r;
    int32_t st; memcpy(&st, resp, 4); return st;
}
void dev_close(int h) { if (h >= 0) ::close(h); }
int dev_try_attach(const char*) { return -ENOSYS; }

// ---------------- message passing ----------------
bool SvcServer::open(const char* name) { fd_ = listen_at(path_for((std::string("/svc/") + name).c_str())); return fd_ >= 0; }
void SvcServer::close() {
    for (int c : clients_) ::close(c);
    clients_.clear();
    if (fd_ >= 0) { ::close(fd_); fd_ = -1; }
}
int SvcServer::recv(void* buf, size_t cap, int64_t timeout_ns, uint64_t* from) {
    if (fd_ < 0) return -EBADF;
    std::vector<pollfd> pf{{fd_, POLLIN, 0}};
    for (int c : clients_) pf.push_back({c, POLLIN, 0});
    int ms = (int)((timeout_ns + 999999) / 1000000); if (ms < 1) ms = 1;
    int r = poll(pf.data(), pf.size(), ms);
    if (r <= 0) return r < 0 && errno != EINTR ? -errno : 0;
    if (pf[0].revents & POLLIN) { int c = accept4(fd_, nullptr, nullptr, SOCK_CLOEXEC); if (c >= 0) clients_.push_back(c); }
    for (size_t i = 1; i < pf.size(); ++i) {
        if (!(pf[i].revents & (POLLIN | POLLHUP))) continue;
        ssize_t n = ::recv(pf[i].fd, buf, cap, 0);
        if (n <= 0) {
            ::close(pf[i].fd);
            for (size_t k = 0; k < clients_.size(); ++k) if (clients_[k] == pf[i].fd) { clients_.erase(clients_.begin() + k); break; }
            continue;
        }
        *from = (uint64_t)pf[i].fd; return (int)n;
    }
    return 0;
}
bool SvcServer::reply(uint64_t from, const void* buf, size_t n) { return send((int)from, buf, n, MSG_NOSIGNAL) >= 0; }

void SvcClient::close() { if (coid_ >= 0) { ::close(coid_); coid_ = -1; } }
int SvcClient::call(const char* name, const void* req, size_t rn, void* resp, size_t cap, int64_t timeout_ns) {
    std::string sp = path_for((std::string("/svc/") + name).c_str());
    struct stat sb;
    uint64_t stamp = stat(sp.c_str(), &sb) == 0 ? ((uint64_t)sb.st_ino << 20) ^ (uint64_t)sb.st_mtim.tv_nsec ^ (uint64_t)sb.st_mtim.tv_sec : 0;
    // The server may have been restarted since we connected: its socket file is new. A stale connection would fail
    // instantly and silently (and a "kill the target" request would look like it had worked), so reconnect.
    if (coid_ >= 0 && stamp != stamp_) close();
    if (coid_ < 0 || name_ != name) {
        close(); name_ = name;
        coid_ = connect_to(sp);
        if (coid_ < 0) { int e = coid_; coid_ = -1; return e; }
        stamp_ = stamp;
    }
    if (send(coid_, req, rn, MSG_NOSIGNAL) < 0) { int e = errno; close(); return -e; }
    int w = wait_readable(coid_, timeout_ns);
    if (w < 0) { close(); return w; }  // a timed-out exchange is abandoned: drop the connection so a late reply cannot mix
    ssize_t n = recv(coid_, resp, cap, 0);
    if (n <= 0) { close(); return -ECONNRESET; }
    return (int)n;
}

// ---------------- processes ----------------
pid_t spawn(const char* path, const std::vector<std::string>& args, const char*, const SpawnLimits& lim, int stdout_fd) {
    pid_t pid = fork();
    if (pid < 0) return -errno;
    if (pid == 0) {
        signal(SIGPIPE, SIG_DFL);
        if (lim.as_bytes) { rlimit rl{lim.as_bytes, lim.as_bytes}; setrlimit(RLIMIT_AS, &rl); }
        if (lim.nproc) { rlimit rl{(rlim_t)lim.nproc, (rlim_t)lim.nproc}; setrlimit(RLIMIT_NPROC, &rl); }
        if (stdout_fd >= 0) { dup2(stdout_fd, 1); dup2(stdout_fd, 2); }
        std::vector<char*> av; av.push_back((char*)path);
        for (auto& a : args) av.push_back((char*)a.c_str());
        av.push_back(nullptr);
        execv(path, av.data());
        _exit(127);
    }
    return pid;
}

}  // namespace bh::plat
