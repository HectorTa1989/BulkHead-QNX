// SPDX-License-Identifier: Apache-2.0
// monolith: the counterfactual. The SAME brakectl, aiperc and infotainment code, compiled into one process as threads
// sharing one address space, with no secpol types and no supervisor restarts. Only the architecture differs; the
// OS, hardware, scenario and faults are identical. This is what a naive "everything in one binary" port looks like.
// It is not a claim about any other operating system.
#include <thread>
#include <unistd.h>

#include "../common/runtime.hpp"
#include "../common/service.hpp"
#include "../platform/platform.hpp"

using namespace bh;

int main() {
    install_stop_handlers();
    plat::set_thread_name("monolith");
    std::thread a(aiperc_run, &g_stop), i(infotainment_run, &g_stop), b(brakectl_run, &g_stop);
    while (!g_stop) { beat(HB_MONOLITH); usleep(10000); }
    b.join(); a.join(); i.join();
    return 0;
}
