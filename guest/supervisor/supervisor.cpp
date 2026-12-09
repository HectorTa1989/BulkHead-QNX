// SPDX-License-Identifier: Apache-2.0
// supervisor: launches the services (each under its own secpol type on QNX), watches them (exit status and
// heartbeats), restarts them, and hosts the host-facing control channel (TCP 7701, docs/PROTOCOL.md section 5).
//
// Design note: the supervisor sits behind the `Supervisor` role described in the spec (V7). This is the "small custom
// supervisor" variant: waitpid + shared-memory heartbeat watchdog. If QPLMS or SLM is available and suitable, it can
// replace this file without touching the services. In Monolith mode the supervisor still starts the process but
// deliberately does NOT restart it (that is part of the counterfactual).
#include <arpa/inet.h>
#include <netinet/in.h>
#include <poll.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <unistd.h>

#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "../common/params.hpp"
#include "../common/runtime.hpp"
#include "../common/service.hpp"
#include "../platform/platform.hpp"

#ifndef BH_BUILD
#define BH_BUILD "dev"
#endif

using namespace bh;

namespace {

struct Svc {
    const char* name; int hb; const char* type; bool harness; size_t as_mb; int nproc; int hb_limit_ms; int prio, cpu;
    pid_t pid = 0; int64_t started = 0, restart_at = 0, hb_count_at_start = 0; int restarts = 0; bool want = false, ready = false, hung = false;
    int entry = -1;
};

std::vector<Svc> g_svcs = {
    {"simhw", HB_SIMHW, "simhw_t", true, 0, 0, 1000, PRIO_SIMHW, 0},
    {"telemetry", HB_TELEMETRY, "telemetry_t", true, 0, 0, 1500, PRIO_TELEMETRY, 0},
    {"chaos", HB_CHAOS, "chaos_t", true, 0, 0, 1500, PRIO_HARNESS, 0},
    {"brakectl", HB_BRAKECTL, "brakectl_t", false, 0, 0, 300, PRIO_SAFETY, CPU_SAFETY},
    {"aiperc", HB_AIPERC, "aiperc_t", false, 256, 0, 500, PRIO_AI, 0},
    {"infotainment", HB_INFO, "infotainment_t", false, 0, 64, 1000, PRIO_TENANT, 0},
    {"monolith", HB_MONOLITH, nullptr, false, 0, 0, 1000, PRIO_SAFETY, -1},
};

Shared* sh = nullptr;
std::string g_bindir;
int g_mode = MODE_BULKHEAD;
struct { uint32_t seed = 1; uint32_t kind = 0; float v0 = 0, gap0 = 0; } g_cfg;

void publish(Svc& s, int state) {
    if (s.entry < 0) return;
    ProcEntry& p = sh->procs[s.entry];
    if (p.state.load() != state) { p.state.store(state); sh->procs_version.fetch_add(1); }
}

bool tenant_restarts() { return g_mode == MODE_BULKHEAD; }  // Monolith: no supervisor restarts

void spawn_svc(Svc& s) {
    std::string path = g_bindir + "/" + s.name;
    plat::SpawnLimits lim; lim.as_bytes = s.as_mb << 20; lim.nproc = s.nproc;
    const char* type = (g_mode == MODE_BULKHEAD || s.harness) ? s.type : nullptr;
    pid_t pid = plat::spawn(path.c_str(), {}, type, lim);
    s.started = plat::now_ns(); s.ready = false; s.hung = false;
    s.hb_count_at_start = (int64_t)sh->hb[s.hb].count.load();
    if (pid <= 0) {
        emit(SRC_SUP, "proc_giveup", 2, s.name, "{}", "cannot start %s: errno %d", s.name, (int)-pid);
        publish(s, PS_DOWN); s.pid = 0; return;
    }
    s.pid = pid;
    if (s.entry >= 0) sh->procs[s.entry].pid.store(pid);
    publish(s, PS_STARTING);
    char d[96]; snprintf(d, sizeof d, "{\"pid\":%d,\"type\":\"%s\"}", pid, type ? type : "none");
    emit(SRC_SUP, "proc_start", 0, s.name, d, "started %s (pid %d%s%s)", s.name, pid, type ? ", secpol type " : ", no secpol type", type ? type : "");
}

void kill_svc(Svc& s) {
    if (s.pid > 0) kill(s.pid, SIGKILL);
    int hp = sh->hb[s.hb].pid.load();
    if (hp > 0 && hp != s.pid && s.ready) kill(hp, SIGKILL);  // `on` may have forked: also kill the heartbeat pid
}

void tick(int64_t now) {
    int status; pid_t w;
    while ((w = waitpid(-1, &status, WNOHANG)) > 0) {
        for (auto& s : g_svcs) {
            if (s.pid != w) continue;
            char d[128];
            if (WIFSIGNALED(status)) snprintf(d, sizeof d, "{\"pid\":%d,\"signal\":%d,\"code\":null}", w, WTERMSIG(status));
            else snprintf(d, sizeof d, "{\"pid\":%d,\"signal\":null,\"code\":%d}", w, WEXITSTATUS(status));
            if (WIFSIGNALED(status)) emit(SRC_SUP, "proc_exit", 2, s.name, d, "%s (pid %d) died on signal %d", s.name, w, WTERMSIG(status));
            else emit(SRC_SUP, "proc_exit", 1, s.name, d, "%s (pid %d) exited with code %d", s.name, w, WEXITSTATUS(status));
            s.pid = 0; s.ready = false;
            if (!s.want) { publish(s, PS_DISABLED); break; }
            bool restart = s.harness || tenant_restarts();
            if (restart && s.restarts < 30) {
                s.restart_at = now + 50 * 1000000LL;  // backoff
                publish(s, PS_RESTARTING);
                emit(SRC_SUP, "proc_restart_scheduled", 0, s.name, "{\"in_ms\":50}", "restart of %s scheduled in 50 ms", s.name);
            } else {
                publish(s, PS_DOWN);
                emit(SRC_SUP, "proc_giveup", 2, s.name, "{}", "%s is NOT restarted (%s)", s.name, restart ? "restart limit" : "monolith policy: no supervisor restarts");
            }
            break;
        }
    }
    for (auto& s : g_svcs) {
        if (!s.want) continue;
        if (s.pid == 0 && s.restart_at && now >= s.restart_at) { s.restart_at = 0; ++s.restarts; if (s.entry >= 0) sh->procs[s.entry].restarts.store(s.restarts); spawn_svc(s); continue; }
        if (s.pid == 0) continue;
        Heartbeat& h = sh->hb[s.hb];
        if (!s.ready) {
            if ((int64_t)h.count.load() > s.hb_count_at_start + 1 && h.last_ns.load() > s.started) {
                s.ready = true;
                int hp = h.pid.load(); if (s.entry >= 0 && hp > 0) sh->procs[s.entry].pid.store(hp);
                publish(s, PS_UP);
                char d[64]; snprintf(d, sizeof d, "{\"pid\":%d}", hp);
                emit(SRC_SUP, "proc_ready", 0, s.name, d, "%s is up and heartbeating (pid %d)", s.name, hp);
            }
            continue;
        }
        int64_t age_ms = (now - h.last_ns.load()) / 1000000;
        if (age_ms > s.hb_limit_ms && !s.hung) {
            s.hung = true;
            char d[96]; snprintf(d, sizeof d, "{\"stale_ms\":%lld,\"limit_ms\":%d}", (long long)age_ms, s.hb_limit_ms);
            emit(SRC_SUP, "proc_hung", 2, s.name, d, "%s heartbeat stale for %lld ms (limit %d ms)", s.name, (long long)age_ms, s.hb_limit_ms);
            publish(s, PS_HUNG);
            if (s.harness || tenant_restarts()) {
                emit(SRC_SUP, "proc_kill", 1, s.name, "{}", "killing hung %s so it can be restarted", s.name);
                kill_svc(s);
            }
        }
    }
}

void service_loop_ms(int ms) {
    int64_t end = plat::now_ns() + (int64_t)ms * 1000000;
    while (plat::now_ns() < end) { tick(plat::now_ns()); usleep(5000); }
}

bool all_up(int timeout_ms) {
    int64_t end = plat::now_ns() + (int64_t)timeout_ms * 1000000;
    while (plat::now_ns() < end) {
        tick(plat::now_ns());
        bool ok = true;
        for (auto& s : g_svcs) if (s.want && !s.ready) ok = false;
        if (ok) return true;
        usleep(5000);
    }
    return false;
}

void set_wants() {
    for (auto& s : g_svcs) {
        bool tenant = !strcmp(s.name, "brakectl") || !strcmp(s.name, "aiperc") || !strcmp(s.name, "infotainment");
        s.want = s.harness || (g_mode == MODE_BULKHEAD ? tenant : !strcmp(s.name, "monolith"));
    }
}

void switch_mode(int mode) {
    // Harness services (simhw, telemetry, chaos) keep running across a mode switch; only the system under test restarts.
    for (auto& s : g_svcs) { if (s.harness) continue; bool was = s.want; s.want = false; s.restart_at = 0; if (was && s.pid > 0) kill_svc(s); }
    service_loop_ms(200);
    for (auto& s : g_svcs) if (!s.harness && s.pid > 0) { kill(s.pid, SIGKILL); }
    service_loop_ms(100);
    g_mode = mode; sh->mode.store(mode);
    set_wants();
    for (auto& s : g_svcs) {
        if (!s.want) { publish(s, PS_DISABLED); continue; }
        if (s.pid == 0 && !s.restart_at) { s.restarts = 0; if (s.entry >= 0) sh->procs[s.entry].restarts.store(0); spawn_svc(s); }
    }
    char d[64]; snprintf(d, sizeof d, "{\"mode\":\"%s\"}", mode == MODE_MONOLITH ? "monolith" : "bulkhead");
    emit(SRC_SUP, "mode_set", 0, "supervisor", d, "stack started in %s mode", mode == MODE_MONOLITH ? "monolith" : "bulkhead");
}

// ---- minimal flat-JSON helpers (the control protocol is flat apart from the optional params) ----
std::string jstr(const std::string& l, const char* key) {
    std::string k = std::string("\"") + key + "\"";
    size_t p = l.find(k); if (p == std::string::npos) return "";
    p = l.find(':', p); if (p == std::string::npos) return "";
    p = l.find('"', p); if (p == std::string::npos) return "";
    size_t e = l.find('"', p + 1); return e == std::string::npos ? "" : l.substr(p + 1, e - p - 1);
}
double jnum(const std::string& l, const char* key, double def) {
    std::string k = std::string("\"") + key + "\"";
    size_t p = l.find(k); if (p == std::string::npos) return def;
    p = l.find(':', p); if (p == std::string::npos) return def;
    return atof(l.c_str() + p + 1);
}

bool ctl_write(const CtlCmd& c) {
    int h = plat::dev_open("/dev/sim/ctl", true); if (h < 0) return false;
    int r = plat::dev_write(h, &c, sizeof c, 100000000); plat::dev_close(h);
    return r == (int)sizeof c;
}

std::string reply_err(const char* e) { std::string s = "{\"ok\":false,\"err\":\""; json_escape_append(s, e); s += "\"}\n"; return s; }

std::string handle(const std::string& line, bool* quit) {
    std::string cmd = jstr(line, "cmd");
    if (cmd == "hello") {
        utsname u{}; uname(&u); std::string un = std::string(u.sysname) + " " + u.nodename + " " + u.release + " " + u.version + " " + u.machine, s;
        s = "{\"ok\":true,\"proto\":1,\"platform\":\""; s += sh->platform; s += "\",\"uname\":\""; json_escape_append(s, un.c_str());
        appendf(s, "\",\"mode\":\"%s\",\"loop_period_us\":%u,\"deadline_us\":%u,\"build\":\"%s\"}\n", g_mode == MODE_MONOLITH ? "monolith" : "bulkhead", sh->period_us.load(), sh->deadline_us.load(), sh->build);
        return s;
    }
    if (cmd == "set_mode") {
        std::string m = jstr(line, "mode");
        if (m != "bulkhead" && m != "monolith") return reply_err("mode must be bulkhead or monolith");
        switch_mode(m == "monolith" ? MODE_MONOLITH : MODE_BULKHEAD);
        if (!all_up(30000)) return reply_err("timeout: not all services came up");
        service_loop_ms(300);
        return "{\"ok\":true}\n";
    }
    if (cmd == "set_slo") {
        uint32_t d = (uint32_t)jnum(line, "deadline_us", 0); if (d < 100) return reply_err("deadline_us too small");
        sh->deadline_us.store(d);
        char dd[64]; snprintf(dd, sizeof dd, "{\"deadline_us\":%u}", d);
        emit(SRC_SUP, "slo_set", 0, "supervisor", dd, "SLO deadline set to %u us", d);
        return "{\"ok\":true}\n";
    }
    if (cmd == "ai_budget") {
        int p = (int)jnum(line, "pct", 100); if (p < 1 || p > 100) return reply_err("pct 1..100");
        sh->ai_budget_pct.store(p); return "{\"ok\":true}\n";
    }
    if (cmd == "scenario") {
        g_cfg.seed = (uint32_t)jnum(line, "seed", 1); g_cfg.kind = jstr(line, "kind") == "cruise" ? 1 : 0;
        g_cfg.v0 = (float)jnum(line, "v0", 0); g_cfg.gap0 = (float)jnum(line, "gap0", 0);
        CtlCmd c{CTL_CONFIG, g_cfg.seed, g_cfg.kind, g_cfg.v0, g_cfg.gap0};
        return ctl_write(c) ? "{\"ok\":true}\n" : reply_err("simhw not reachable");
    }
    if (cmd == "reset") {
        for (auto& s : g_svcs) if (s.want && s.pid == 0 && !s.restart_at) { s.restart_at = plat::now_ns(); }
        for (auto& s : g_svcs) if (s.want && s.hung) kill_svc(s);
        if (!all_up(15000)) return reply_err("timeout: services not up for reset");
        sh->arm.fault = 0; sh->arm.seq.fetch_add(1); sh->t_start_ns.store(0); sh->ai_budget_pct.store(100);
        // drain stale events so the run starts clean
        CtlCmd cfg{CTL_CONFIG, g_cfg.seed, g_cfg.kind, g_cfg.v0, g_cfg.gap0}; ctl_write(cfg);
        CtlCmd c{CTL_RESET, 0, 0, 0, 0};
        if (!ctl_write(c)) return reply_err("simhw not reachable");
        emit(SRC_SUP, "scenario_reset", 0, "supervisor", "{}", "scenario reset (seed %u, %s)", g_cfg.seed, g_cfg.kind ? "cruise" : "approach");
        return "{\"ok\":true}\n";
    }
    if (cmd == "start") {
        sh->t_start_ns.store(plat::now_ns());
        CtlCmd c{CTL_START, 0, 0, 0, 0};
        if (!ctl_write(c)) return reply_err("simhw not reachable");
        emit(SRC_SUP, "scenario_start", 0, "supervisor", "{}", "scenario started");
        return "{\"ok\":true}\n";
    }
    if (cmd == "inject") {
        std::string f = jstr(line, "fault");
        int id = f.size() == 3 && f[0] == 'F' ? atoi(f.c_str() + 1) : 0;
        if (id < 1 || id > 14 || id == 10) return reply_err("unknown fault");
        const char* plat_name = sh->platform;
        bool linux_ref = strcmp(plat_name, "qnx") != 0;
        if (linux_ref && (id == 2 || id == 7 || id == 8 || id == 11)) return reply_err("unsupported: needs QNX secpol or priority caps (not enforceable on the Linux reference)");
        if (id == 14) return reply_err("unsupported: supervisor restart (designed safe state) is not implemented in this build");
        sh->arm.at_s = (float)jnum(line, "at_s", 1.0);
        sh->arm.when = jstr(line, "when") == "brake_onset" ? 1 : 0;
        for (int i = 0; i < 4; ++i) { char k[4] = {'p', (char)('0' + i), 0, 0}; sh->arm.params[i] = (int)jnum(line, k, 0); }
        sh->arm.fault = id;
        sh->arm.seq.fetch_add(1, std::memory_order_release);
        return "{\"ok\":true,\"fault\":\"" + f + "\"}\n";
    }
    if (cmd == "status") {
        std::string s; appendf(s, "{\"ok\":true,\"mode\":\"%s\",\"deadline_us\":%u,\"procs\":[", g_mode == MODE_MONOLITH ? "monolith" : "bulkhead", sh->deadline_us.load());
        bool first = true;
        for (auto& p : sh->procs) if (p.name[0]) { appendf(s, "%s{\"name\":\"%s\",\"state\":%d,\"pid\":%d}", first ? "" : ",", p.name, p.state.load(), p.pid.load()); first = false; }
        s += "]}\n"; return s;
    }
    if (cmd == "shutdown") { *quit = true; return "{\"ok\":true}\n"; }
    return reply_err("unknown cmd");
}

int listen_tcp(int port) {
    int fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
    int one = 1; setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
    sockaddr_in a{}; a.sin_family = AF_INET; a.sin_addr.s_addr = htonl(INADDR_ANY); a.sin_port = htons(port);
    if (bind(fd, (sockaddr*)&a, sizeof a) != 0 || listen(fd, 4) != 0) { close(fd); return -1; }
    return fd;
}

}  // namespace

int main(int, char** argv) {
    install_stop_handlers();
    signal(SIGPIPE, SIG_IGN);
    const char* plat_env = getenv("BULKHEAD_PLATFORM");
    sh = shared_create(plat_env && *plat_env ? plat_env : plat::platform_name(), BH_BUILD);
    if (!sh) { fprintf(stderr, "supervisor: cannot create shared memory\n"); return 1; }
    const char* pe = getenv("BULKHEAD_PERIOD_US"); sh->period_us.store(pe ? (uint32_t)atoi(pe) : LOOP_PERIOD_US_DEFAULT);
    std::string self = argv[0]; size_t sl = self.rfind('/');
    g_bindir = getenv("BULKHEAD_BIN") ? getenv("BULKHEAD_BIN") : (sl == std::string::npos ? "." : self.substr(0, sl));
    setenv("BULKHEAD_BIN", g_bindir.c_str(), 1);
    setenv("BULKHEAD_RUN", plat::run_dir(), 1);
    plat::set_thread_name("supervisor");
    plat::rt_setup({PRIO_HARNESS + 5, 0, false});
    int idx = 0;
    for (auto& s : g_svcs) {
        s.entry = idx; ProcEntry& p = sh->procs[idx++];
        snprintf(p.name, sizeof p.name, "%s", s.name); snprintf(p.type, sizeof p.type, "%s", (g_mode == MODE_BULKHEAD && s.type) ? s.type : "");
        p.prio = s.prio; p.cpu = s.cpu; p.state.store(PS_DISABLED);
    }
    int ls = listen_tcp(CONTROL_PORT);
    if (ls < 0) { fprintf(stderr, "supervisor: cannot listen on %d\n", CONTROL_PORT); return 1; }
    const char* sm = getenv("BULKHEAD_START_MODE");
    switch_mode(sm && !strcmp(sm, "monolith") ? MODE_MONOLITH : MODE_BULKHEAD);

    std::vector<int> clients; std::vector<std::string> bufs;
    bool quit = false;
    while (!g_stop && !quit) {
        std::vector<pollfd> pf{{ls, POLLIN, 0}};
        for (int c : clients) pf.push_back({c, POLLIN, 0});
        poll(pf.data(), pf.size(), 10);
        tick(plat::now_ns());
        if (pf[0].revents & POLLIN) { int c = accept4(ls, nullptr, nullptr, SOCK_CLOEXEC); if (c >= 0) { clients.push_back(c); bufs.emplace_back(); } }
        for (size_t i = 1; i < pf.size(); ++i) {
            if (!(pf[i].revents & (POLLIN | POLLHUP))) continue;
            char b[1024]; ssize_t n = recv(pf[i].fd, b, sizeof b, 0);
            size_t ci = i - 1;
            if (n <= 0) { close(clients[ci]); clients.erase(clients.begin() + ci); bufs.erase(bufs.begin() + ci); break; }
            bufs[ci].append(b, n);
            size_t nl;
            while ((nl = bufs[ci].find('\n')) != std::string::npos) {
                std::string line = bufs[ci].substr(0, nl); bufs[ci].erase(0, nl + 1);
                std::string resp = handle(line, &quit);
                send(clients[ci], resp.data(), resp.size(), MSG_NOSIGNAL);
            }
        }
    }
    for (auto& s : g_svcs) if (s.pid > 0) kill(s.pid, SIGKILL);
    for (int c : clients) close(c);
    shm_unlink("/bh_shared");
    return 0;
}
