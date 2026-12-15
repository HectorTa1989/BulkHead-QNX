// SPDX-License-Identifier: Apache-2.0
// telemetry: observability. Drains the lock-free rings (loop latency, events from every process), reads the plant
// status through the device, and streams JSON Lines on TCP 7700 (docs/PROTOCOL.md section 4). Never prints from hot
// paths; nothing it does can block the safety loop (the rings are single-producer lock-free).
#include <arpa/inet.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/utsname.h>
#include <unistd.h>

#include <algorithm>
#include <cmath>
#include <string>
#include <vector>

#include "../common/params.hpp"
#include "../common/runtime.hpp"
#include "../common/service.hpp"
#include "../platform/platform.hpp"

using namespace bh;

namespace {

const char* kSrc[SRC_COUNT] = {"simhw", "simhw", "brakectl", "brakectl", "aiperc", "infotainment", "chaos", "supervisor"};
const char* kPhase[] = {"idle", "ready", "running", "stopped", "crashed"};
const char* kBrakeSrc[] = {"none", "brakectl", "deadman", "other"};
const char* kProcState[] = {"down", "starting", "up", "hung", "restarting", "disabled"};
const char* kSev[] = {"info", "warn", "crit"};

int listen_tcp(int port) {
    int fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
    int one = 1; setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
    sockaddr_in a{}; a.sin_family = AF_INET; a.sin_addr.s_addr = htonl(INADDR_ANY); a.sin_port = htons(port);
    if (bind(fd, (sockaddr*)&a, sizeof a) != 0 || listen(fd, 8) != 0) { close(fd); return -1; }
    return fd;
}

std::string hello(Shared* sh) {
    utsname u{}; uname(&u);
    std::string s = "{\"t\":\"hello\",\"proto\":1,\"platform\":\"";
    s += sh->platform; s += "\",\"uname\":\"";
    std::string un = std::string(u.sysname) + " " + u.nodename + " " + u.release + " " + u.version + " " + u.machine;
    json_escape_append(s, un.c_str());
    appendf(s, "\",\"mode\":\"%s\",\"loop_period_us\":%u,\"deadline_us\":%u,\"build\":\"", sh->mode.load() == MODE_MONOLITH ? "monolith" : "bulkhead",
            sh->period_us.load(), sh->deadline_us.load());
    json_escape_append(s, sh->build);
    s += "\"}\n";
    return s;
}

std::string procs_msg(Shared* sh) {
    std::string s;
    appendf(s, "{\"t\":\"procs\",\"mode\":\"%s\",\"procs\":[", sh->mode.load() == MODE_MONOLITH ? "monolith" : "bulkhead");
    bool first = true;
    for (int i = 0; i < MAX_PROCS; ++i) {
        ProcEntry& p = sh->procs[i];
        if (!p.name[0]) continue;
        if (!first) s += ',';
        first = false;
        int st = p.state.load(); if (st < 0 || st > 5) st = 0;
        appendf(s, "{\"name\":\"%s\",\"pid\":%d,\"state\":\"%s\",\"restarts\":%d,\"type\":", p.name, p.pid.load(), kProcState[st], p.restarts.load());
        if (p.type[0]) appendf(s, "\"%s\"", p.type); else s += "null";
        appendf(s, ",\"prio\":%d,\"cpu\":%d}", p.prio, p.cpu);
    }
    s += "]}\n";
    return s;
}

}  // namespace

int main() {
    install_stop_handlers();
    Shared* sh = shared();
    plat::set_thread_name("telemetry");
    plat::rt_setup({PRIO_TELEMETRY, 0, false});
    int ls = listen_tcp(TELEMETRY_PORT);
    if (ls < 0) { fprintf(stderr, "telemetry: cannot listen on %d\n", TELEMETRY_PORT); return 1; }
    std::vector<int> clients;
    int hs = -1;
    uint32_t ev_id = 0, seq = 0, procs_ver_sent = ~0u;
    int prev_phase = -1;
    int64_t next = plat::now_ns(), last_tick = next, last_procs = 0;
    StatusFrame st{}; bool have_status = false;
    std::string out;

    auto broadcast = [&](const std::string& line) {
        for (size_t i = 0; i < clients.size();) {
            ssize_t r = send(clients[i], line.data(), line.size(), MSG_NOSIGNAL | MSG_DONTWAIT);
            if (r != (ssize_t)line.size()) { close(clients[i]); clients.erase(clients.begin() + i); }
            else ++i;
        }
    };
    auto event_line = [&](const char* src, const char* kind, int sev, const char* proc, const char* msg, const char* detail, int64_t ts_ns) {
        char id[16]; snprintf(id, sizeof id, "E%06u", ++ev_id);
        int64_t t0 = sh->t_start_ns.load();
        std::string s;
        appendf(s, "{\"t\":\"event\",\"id\":\"%s\",\"ts_ms\":%lld,\"t_s\":", id, (long long)(ts_ns / 1000000));
        if (t0 > 0 && ts_ns >= t0) appendf(s, "%.3f", (ts_ns - t0) / 1e9); else s += "null";
        appendf(s, ",\"src\":\"%s\",\"kind\":\"%s\",\"sev\":\"%s\",\"proc\":\"", src, kind, kSev[sev > 2 ? 2 : sev]);
        json_escape_append(s, proc); s += "\",\"msg\":\"";
        json_escape_append(s, msg);
        appendf(s, "\",\"detail\":%s}\n", detail && *detail ? detail : "{}");
        broadcast(s);
    };

    while (!g_stop) {
        next += 50 * 1000000LL;
        plat::sleep_until_ns(next);
        int64_t now = plat::now_ns();
        beat(HB_TELEMETRY);

        // new clients
        pollfd pf{ls, POLLIN, 0};
        while (poll(&pf, 1, 0) > 0 && (pf.revents & POLLIN)) {
            int c = accept4(ls, nullptr, nullptr, SOCK_CLOEXEC | SOCK_NONBLOCK);
            if (c < 0) break;
            int one = 1; setsockopt(c, IPPROTO_TCP, TCP_NODELAY, &one, sizeof one);
            std::string h = hello(sh); send(c, h.data(), h.size(), MSG_NOSIGNAL);
            std::string p = procs_msg(sh); send(c, p.data(), p.size(), MSG_NOSIGNAL);
            clients.push_back(c);
        }

        // plant status
        if (hs < 0) { int h = plat::dev_open("/dev/sim/status", false); if (h >= 0) hs = h; }
        if (hs >= 0) {
            int r = plat::dev_read(hs, &st, sizeof st, 5000000);
            if (r == (int)sizeof st) have_status = true;
            else { plat::dev_close(hs); hs = -1; have_status = false; }  // simhw restarted: reopen next tick
        }
        if (!have_status) { memset(&st, 0, sizeof st); st.phase = PH_IDLE; st.gap = RADAR_MAX_RANGE; }

        // events from every producer, in ring order (per-ring order is exact; across rings ordered by timestamp below)
        std::vector<EventRec> evs;
        for (int i = 0; i < SRC_COUNT; ++i) { EventRec e; while (sh->ev[i].pop(e)) evs.push_back(e); }
        std::stable_sort(evs.begin(), evs.end(), [](const EventRec& a, const EventRec& b) { return a.ts_ns < b.ts_ns; });

        if (st.phase != prev_phase) {  // scenario transitions derived from the plant status
            std::string s; appendf(s, "{\"t\":\"scenario\",\"phase\":\"%s\",\"seed\":0,\"fault\":null}\n", kPhase[st.phase]);
            broadcast(s);
            if (prev_phase == PH_RUNNING && (st.phase == PH_STOPPED || st.phase == PH_CRASHED)) {
                char d[160]; snprintf(d, sizeof d, "{\"outcome\":\"%s\",\"final_gap_m\":%.3f,\"min_gap_m\":%.3f,\"final_v\":%.3f}",
                                      st.phase == PH_CRASHED ? "crashed" : "stopped", st.gap, st.min_gap, st.car_v);
                char m[96]; snprintf(m, sizeof m, "scenario ended: %s, final gap %.2f m", st.phase == PH_CRASHED ? "crashed" : "stopped", st.gap);
                event_line("simhw", "scenario_end", st.phase == PH_CRASHED ? 2 : 0, "simhw", m, d, now);
            }
            prev_phase = st.phase;
        }
        for (auto& e : evs) event_line(kSrc[e.src < SRC_COUNT ? e.src : 0], e.kind, e.sev, e.proc, e.msg, e.detail, e.ts_ns);

        // loop latency window
        std::vector<uint32_t> lat; LatRec lr; uint32_t deadline = sh->deadline_us.load(), period = sh->period_us.load();
        int misses = 0, n = 0; uint32_t mx = 0;
        while (sh->lat.pop(lr)) { ++n; lat.push_back(lr.resp_us); if (lr.resp_us > deadline) ++misses; mx = std::max(mx, lr.resp_us); }
        double win_ms = (now - last_tick) / 1e6; last_tick = now;
        int expected = (int)(win_ms * 1000.0 / period);
        if (n < expected - 1) misses += (expected - n - 1);  // releases that never completed count as misses (tolerance 1 for window edges)
        std::vector<uint32_t> sorted = lat; std::sort(sorted.begin(), sorted.end());
        uint32_t p50 = sorted.empty() ? 0 : sorted[sorted.size() / 2], p99 = sorted.empty() ? 0 : sorted[std::min(sorted.size() - 1, (size_t)(sorted.size() * 0.99))];
        if (lat.size() > 64) { std::sort(lat.begin(), lat.end(), std::greater<uint32_t>()); lat.resize(64); }
        if (misses > 0 && st.phase != PH_IDLE) {
            char d[64]; snprintf(d, sizeof d, "{\"n\":%d,\"max_us\":%u}", misses, mx);
            char m[96]; snprintf(m, sizeof m, "%d deadline miss(es) in the last 50 ms window, worst response %u us (deadline %u us)", misses, mx, deadline);
            event_line("brakectl", "deadline_miss", 1, "brakectl", m, d, now);
        }

        // tick
        out.clear();
        int64_t t0 = sh->t_start_ns.load();
        (void)t0;
        appendf(out, "{\"t\":\"tick\",\"seq\":%u,\"ts_ms\":%lld,\"phase\":\"%s\",\"t_s\":%.3f,", ++seq, (long long)(now / 1000000), kPhase[st.phase], st.t_s);
        appendf(out, "\"car\":{\"x\":%.3f,\"v\":%.3f,\"a\":%.3f},\"obs\":{\"x\":%.3f,\"v\":%.3f},\"gap\":%.3f,", st.car_x, st.car_v, st.car_a, st.obs_x, st.obs_v, st.gap);
        appendf(out, "\"brake\":{\"cmd\":%.3f,\"applied\":%.3f,\"src\":\"%s\",\"writers\":%d},", st.brake_cmd, st.brake_applied, kBrakeSrc[st.brake_src & 3], st.writers);
        appendf(out, "\"loop\":{\"n\":%d,\"lat_us\":[", n);
        for (size_t i = 0; i < lat.size(); ++i) appendf(out, "%s%u", i ? "," : "", lat[i]);
        appendf(out, "],\"p50_us\":%u,\"p99_us\":%u,\"max_us\":%u,\"misses\":%d,\"deadline_us\":%u,\"period_us\":%u},", p50, p99, mx, misses, deadline, period);
        int ai_state = sh->ai.state.load(); int64_t ai_last = sh->ai.last_ns.load();
        long age_ms = ai_last ? (long)((now - ai_last) / 1000000) : -1;
        const char* ai_s = ai_state == 1 && age_ms >= 0 && age_ms < 200 ? "ok" : (ai_state ? "stale" : "none");
        appendf(out, "\"ai\":{\"state\":\"%s\",\"stage\":%d,\"risk\":%.3f,\"age_ms\":%ld,\"budget_pct\":%d},", ai_s, sh->ai.stage.load(), std::max(0.0f, sh->ai.risk.load()), age_ms, sh->ai_budget_pct.load());
        appendf(out, "\"wd\":{\"deadman_ms_left\":%d,\"tripped\":%s}}\n", st.deadman_ms_left, (st.flags & 1) ? "true" : "false");
        broadcast(out);

        uint32_t pv = sh->procs_version.load();
        if (pv != procs_ver_sent || now - last_procs > 500000000LL) { broadcast(procs_msg(sh)); procs_ver_sent = pv; last_procs = now; }
    }
    return 0;
}
