// SPDX-License-Identifier: Apache-2.0
#include "runtime.hpp"

#include <fcntl.h>
#include <sys/mman.h>
#include <unistd.h>

#include <signal.h>

#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <new>

#include "../platform/platform.hpp"

namespace bh {

static Shared* g_shared = nullptr;
static const char* kShmName = "/bh_shared";

static Shared* map_it(int fd) {
    void* p = mmap(nullptr, sizeof(Shared), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    return p == MAP_FAILED ? nullptr : (Shared*)p;
}

Shared* shared_create(const char* platform, const char* build) {
    shm_unlink(kShmName);
    int fd = shm_open(kShmName, O_CREAT | O_RDWR | O_EXCL, 0600);
    if (fd < 0) return nullptr;
    if (ftruncate(fd, sizeof(Shared)) != 0) { close(fd); return nullptr; }
    Shared* s = map_it(fd);
    close(fd);
    if (!s) return nullptr;
    memset((void*)s, 0, sizeof(Shared));  // zero == valid initial state for every atomic/ring member
    new (s) Shared();                      // run constructors (atomics with non-zero defaults)
    s->magic = SHARED_MAGIC;
    snprintf(s->platform, sizeof s->platform, "%s", platform);
    snprintf(s->build, sizeof s->build, "%s", build);
    g_shared = s;
    return s;
}

Shared* shared() {
    if (g_shared) return g_shared;
    for (int i = 0; i < 100 && !g_shared; ++i) {  // supervisor may still be creating it
        int fd = shm_open(kShmName, O_RDWR, 0);
        if (fd >= 0) { g_shared = map_it(fd); close(fd); }
        if (!g_shared) usleep(50 * 1000);
    }
    if (!g_shared || g_shared->magic != SHARED_MAGIC) { fprintf(stderr, "bulkhead: shared memory not available\n"); _exit(70); }
    return g_shared;
}

void appendf(std::string& out, const char* fmt, ...) {
    char buf[512];
    va_list ap; va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof buf, fmt, ap);
    va_end(ap);
    if (n < 0) return;
    if ((size_t)n < sizeof buf) { out.append(buf, n); return; }
    std::string big(n + 1, '\0');
    va_start(ap, fmt); vsnprintf(&big[0], big.size(), fmt, ap); va_end(ap);
    out.append(big.c_str(), n);
}

void json_escape_append(std::string& out, const char* s) {
    for (; *s; ++s) {
        unsigned char c = (unsigned char)*s;
        if (c == '"' || c == '\\') { out += '\\'; out += (char)c; }
        else if (c < 0x20) { char b[8]; snprintf(b, sizeof b, "\\u%04x", c); out += b; }
        else out += (char)c;
    }
}

void emit(Src src, const char* kind, int sev, const char* proc, const char* detail_json, const char* fmt, ...) {
    EventRec e;
    memset(&e, 0, sizeof e);
    e.ts_ns = plat::now_ns(); e.sev = (uint8_t)sev; e.src = (uint8_t)src;
    snprintf(e.kind, sizeof e.kind, "%s", kind);
    snprintf(e.proc, sizeof e.proc, "%s", proc ? proc : "");
    va_list ap; va_start(ap, fmt);
    vsnprintf(e.msg, sizeof e.msg, fmt, ap);
    va_end(ap);
    snprintf(e.detail, sizeof e.detail, "%s", detail_json ? detail_json : "{}");
    shared()->ev[src].push(e);
}

void beat(int slot) {
    Shared* s = shared();
    s->hb[slot].last_ns.store(plat::now_ns(), std::memory_order_relaxed);
    s->hb[slot].count.fetch_add(1, std::memory_order_relaxed);
    s->hb[slot].pid.store((int32_t)getpid(), std::memory_order_relaxed);
}

}  // namespace bh

namespace bh {

volatile bool g_stop = false;
static void on_term(int) { g_stop = true; }
void install_stop_handlers() {
    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_term;
    sigaction(SIGTERM, &sa, nullptr);
    sigaction(SIGINT, &sa, nullptr);
}

}  // namespace bh
