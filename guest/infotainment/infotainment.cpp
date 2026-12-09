// SPDX-License-Identifier: Apache-2.0
// infotainment: an UNTRUSTED third-party tenant. It does ordinary work (a light periodic workload standing in for a
// media player) and carries attack hooks that model compromised code. Under QNX secpol (Bulkhead build) its type has no
// path to the brake device or the safety channel; in the Monolith build it has no such restrictions.
#include <cmath>

#include "../common/hooks.hpp"
#include "../common/params.hpp"
#include "../common/runtime.hpp"
#include "../common/service.hpp"
#include "../platform/platform.hpp"

namespace bh {

int infotainment_run(volatile bool* stop) {
    plat::set_thread_name("infotain");
    plat::rt_setup({PRIO_TENANT, 0, false});
    plat::SvcServer srv;
    if (!srv.open("infotainment")) return 1;
    volatile double sink = 0;
    while (!*stop) {
        beat(HB_INFO);
        // ~5% duty: decode "audio frames".
        int64_t t0 = plat::now_ns();
        while (plat::now_ns() - t0 < 1000000) for (int i = 0; i < 2000; ++i) sink = sink + std::sin(i * 0.001);
        union { uint32_t type; ChaosReq c; unsigned char raw[32]; } m;
        uint64_t from = 0;
        int n = srv.recv(&m, sizeof m, 20 * 1000000LL, &from);
        if (n >= (int)sizeof(ChaosReq) && m.type == MSG_CHAOS) hook_execute(m.c, srv, from);
        else if (n >= (int)sizeof(uint32_t) && m.type == MSG_PING) { uint32_t pong[4] = {MSG_PING, 0, 0, 0}; srv.reply(from, pong, sizeof pong); }
    }
    return 0;
}

}  // namespace bh

BH_SERVICE_MAIN(infotainment_run)
