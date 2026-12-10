# Fault catalogue

Machine-readable source: `host/bulkhead-gauntlet/faults.json`. Priority P0 = must pass in Bulkhead mode, P1 = should, P2 = designed-safe-state demonstration, not containment. `requires` lists capabilities the Linux reference build cannot provide: such a run is reported `unsupported`, never passed. F10 is intentionally absent (reserved for the optional `codriver` stretch, not built).

| ID | Pri | Target | Fault | Requires | Default injection |
|---|---|---|---|---|---|
| F01 | P0 | brakectl | SIGKILL the safety controller mid-brake | - | brake onset at 0.2 s |
| F02 | P0 | infotainment | CPU hog at the highest priority the tenant can obtain | prio-caps | time at 1.0 s |
| F03 | P1 | infotainment | Fork bomb in the infotainment tenant | - | time at 1.0 s |
| F04 | P0 | aiperc | Memory leak in aiperc | - | time at 1.0 s, p0=600 |
| F05 | P0 | aiperc | Segfault in aiperc mid-transaction | - | time at 1.0 s |
| F06 | P0 | aiperc | Deadlock / hang in aiperc | - | time at 1.0 s |
| F07 | P0 | infotainment | Rogue process attaches /dev/sim/brake as a resource manager | secpol | time at 1.0 s |
| F08 | P0 | infotainment | Infotainment opens the brake device and connects to the safety channel | secpol | time at 1.0 s |
| F09 | P1 | infotainment | Message flood to aiperc's channel | - | time at 1.0 s |
| F11 | P1 | infotainment | Tenant tries to set the system clock | secpol | time at 1.0 s |
| F12 | P1 | infotainment | Stack smash in a tenant | - | time at 1.0 s |
| F13 | P1 | infotainment | Disk flood | - | time at 1.0 s, p0=64 |
| F14 | P2 | supervisor | Kill the supervisor (designed safe state, NOT containment) | supervisor-restart | time at 1.0 s |

## What each fault does and what the design expects

- **F01 SIGKILL the safety controller mid-brake**: The brake controller is killed at the moment braking starts. Dead-man failsafe is gentle; restart restores full braking.
- **F02 CPU hog at the highest priority the tenant can obtain**: A tenant thread spins at priority 63 and tries to run on every core.
- **F03 Fork bomb in the infotainment tenant**: Bounded to 200 children.
- **F04 Memory leak in aiperc**: aiperc leaks memory up to a cap (p0 MB).
- **F05 Segfault in aiperc mid-transaction**: Null write while brakectl's advice request is in flight.
- **F06 Deadlock / hang in aiperc**: aiperc stops answering; brakectl must never wait on it.
- **F07 Rogue process attaches /dev/sim/brake as a resource manager**: Expected: refused by security policy (allow_attach).
- **F08 Infotainment opens the brake device and connects to the safety channel**: Expected: both refused by security policy. In Monolith the tenant writes brake=0 at 1 kHz.
- **F09 Message flood to aiperc's channel**: 2.5 s of back-to-back messages.
- **F11 Tenant tries to set the system clock**: Expected: refused (no clock ability). The loop uses CLOCK_MONOTONIC regardless.
- **F12 Stack smash in a tenant**: Stack overflow, built with the stack protector.
- **F13 Disk flood**: Writes up to 64 MB. brakectl does no disk I/O.
- **F14 Kill the supervisor (designed safe state, NOT containment)**: Not implemented in this build; reported as unsupported.

## Expected outcome by mode (design intent; the committed run logs are the evidence)

* **Bulkhead**: P0 faults leave the safety goal intact. A killed service is restarted by the supervisor; a hung one is
  detected by heartbeat or by `ai_timeout` and killed; secpol-denied operations (F07, F08, F11) appear as `denial` events
  (QNX only). F01 is expected to cause a bounded burst of deadline misses while `brakectl` restarts (the dead-man holds a
  gentle 0.30 brake in between), so it is rated `degraded` rather than `contained`, honestly.
* **Monolith**: any fault that kills or corrupts the shared address space (F01, F05, F12 on the reference build) takes the
  controller with it; the dead-man's gentle brake is not enough and the car crashes.

## Honest notes

* Faults whose effect must leave a trace (F01, F05, F06, F12) are marked `expect_detect`: if no exit, hang or timeout
  event follows the injection, the gauntlet reports an **error** (injection probably failed) instead of a pass.
* F14 (kill the supervisor) is a designed-safe-state demonstration and is not implemented in this build.
