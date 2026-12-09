// SPDX-License-Identifier: Apache-2.0
// Fault/attack hooks compiled into the tenants (aiperc, infotainment). They model latent bugs and compromised code:
// the Gauntlet (chaos) triggers them over the service's message-passing channel. The code that runs is the same in
// Bulkhead and Monolith builds. What differs is what the architecture lets it reach.
#pragma once
#include "proto.hpp"
#include "../platform/platform.hpp"

namespace bh {

// Executes one hook. Quick ops reply through `srv` and return. Ops that never return (crash, hang, stack smash)
// intentionally never reply: the requester is expected to time out. Long ops reply first, then keep running in a
// helper thread.
void hook_execute(const ChaosReq& rq, plat::SvcServer& srv, uint64_t from);

}  // namespace bh
