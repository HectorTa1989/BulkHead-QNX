// SPDX-License-Identifier: Apache-2.0
// Day-0 spike probe for V6 (secpol). Reuses the project's QNX platform layer, so a pass here also tests plat_qnx.cpp.
// NEVER COMPILED OR RUN yet. Build: see scripts/spikes/spikes.sh (links guest/platform/plat_qnx.cpp).
// Usage: probe_secpol server <path> | client <path> | rogue <path>
//   server: becomes a resource manager for <path> and stays up.   client: open()s <path>.   rogue: tries to attach.
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include "../../guest/platform/platform.hpp"

int main(int argc, char** argv) {
    if (argc < 3) { fprintf(stderr, "usage: %s server|client|rogue <path>\n", argv[0]); return 2; }
    using namespace bh;
    if (!strcmp(argv[1], "server")) {
        int r = plat::dev_try_attach(argv[2]);
        printf("RESULT op=resmgr_attach path=%s status=%s errno=%d\n", argv[2], r == 0 ? "ALLOWED" : "DENIED", r == 0 ? 0 : -r);
        if (r == 0) for (;;) sleep(3600);
        return 1;
    }
    if (!strcmp(argv[1], "rogue")) {
        int r = plat::dev_try_attach(argv[2]);
        printf("RESULT op=resmgr_attach path=%s status=%s errno=%d (%s)\n", argv[2], r == 0 ? "ALLOWED" : "DENIED", r == 0 ? 0 : -r, r == 0 ? "-" : strerror(-r));
        return r == 0 ? 3 : 0;  // exit 3 = the attack WORKED
    }
    int fd = open(argv[2], O_RDWR);
    printf("RESULT op=open path=%s status=%s errno=%d (%s)\n", argv[2], fd >= 0 ? "ALLOWED" : "DENIED", fd >= 0 ? 0 : errno, fd >= 0 ? "-" : strerror(errno));
    return fd >= 0 ? 0 : 1;
}
