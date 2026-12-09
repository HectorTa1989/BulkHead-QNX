// SPDX-License-Identifier: Apache-2.0
// Common scaffolding for service executables and for the Monolith build (same code, different main()).
#pragma once
#include <signal.h>

#include <cstdlib>

namespace bh {

extern volatile bool g_stop;  // set by SIGTERM/SIGINT in process mode; set by the monolith main in thread mode
void install_stop_handlers();

int simhw_run(volatile bool* stop);
int brakectl_run(volatile bool* stop);
int aiperc_run(volatile bool* stop);
int infotainment_run(volatile bool* stop);

}  // namespace bh

// Process-mode main(): compiled into every service except in the Monolith build (-DBH_NO_MAIN).
#ifndef BH_NO_MAIN
#define BH_SERVICE_MAIN(fn)                              \
    int main() {                                         \
        bh::install_stop_handlers();                     \
        return bh::fn(&bh::g_stop);                      \
    }
#else
#define BH_SERVICE_MAIN(fn)
#endif
