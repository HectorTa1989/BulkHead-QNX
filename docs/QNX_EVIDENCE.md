# QNX run evidence

On 2026-12-15, the eight QNX x86_64 binaries were built with QNX SDP 8 and run in the QNX SDP 8 QEMU quickstart image. The dashboard received a `platform: qnx` hello with `QNX qnxqemu 8.0.0 ... x86pc` and recorded guest telemetry in [the raw JSONL log](../evidence/runs/20261215/dashboard/dashboard-20261214T224447Z.jsonl). The [narrated walkthrough](../submission/Bulkhead_QNX_walkthrough.mp4) shows live dashboard actions against that guest.

## Observed comparison

| Mode | Fault | Observed guest result |
|---|---|---|
| Bulkhead | none, seed 1 | Stopped with 5.13 m margin |
| Monolith | F05 AI segfault, seed 1 | Monolith exited on signal 11; collision at about 10 m/s |
| Bulkhead | F05 AI segfault, seed 1 | `aiperc` exited on signal 11; supervisor restarted it; vehicle stopped with 5.12 m margin |

These are guest outcomes for one seed and fault, not a complete QNX gauntlet or timing validation. The QEMU host used software emulation because KVM was unavailable; frequent deadline misses make the absolute latency and deadline metrics unsuitable for a real-time claim.

The quickstart image had no `/proc/boot/secpol.bin`, so this run used the explicit `BULKHEAD_NO_SECPOL=1` development option. Process isolation and restart were observed. Security policy enforcement, denied access, `on -T` labels, and resource-limit enforcement were **not** verified in this run. The policy and image snippets remain source artifacts pending a security-enabled QNX image test.
