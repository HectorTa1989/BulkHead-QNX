# LINUX REFERENCE RUN: NOT QNX

Output of the Linux reference build of Bulkhead on a shared 2-core sandbox: same service code, a Linux platform layer
(Unix sockets instead of QNX resource managers and message passing, no secpol, emulated AI budget). It demonstrates the
containment logic and the harness. It says nothing about QNX timing or QNX security behaviour.

`results.json` (schema `bulkhead.results/1`), `index.html` (the containment report), `postmortems/` (checker-verified,
templated), `runs/<stamp>/` (raw telemetry for every run, the evidence behind every number).

`at5/` is a same-seed re-run (the gauntlet's `--verify-seeds`) of F01, F05, F06 and F12 in both modes: the crash / no-crash outcome matched in 8 of 8 fault-mode pairs and the strict verdict in 7 of 8 (Bulkhead F06 flipped between `degraded` and `contained` on one deadline miss).

Expected noise: host scheduling jitter adds an occasional 1-2 deadline misses to a Bulkhead run (rated `degraded` by the
strict rule). Containment results (crash or no crash, blast radius) are stable across repeated runs.

Provenance: generated from the working tree at commit 01523c8 plus the harness fixes committed afterwards in 42579b4 (the report's `build` field shows the HEAD at run time). Reproduce with the command in the top-level `README.md`; expect small run-to-run differences.
