# Decisions, assumptions and known limitations

1. **Two platform layers.** The services are written once against `platform.hpp`. The Linux layer exists so the logic,
   the harness and the A/B experiment can be built and tested without QNX. It is never presented as QNX: its outputs are
   labelled `LINUX REFERENCE RUN: NOT QNX` and live only in `reference-linux/`.
2. **The QNX layer is unverified.** It was written from the QNX documentation without a compiler or target. Every QNX call
   is tagged with the spike (V1..V10) that must confirm it. Expect compile and semantic fixes on Day 0.
3. **Dead-man model.** `simhw` applies a 0.30 brake after 150 ms without a write. A stronger failsafe would rescue the
   Monolith crash case and shrink the A/B gap; a weaker one makes every controller death fatal. 0.30 is a stated assumption
   (comfort-limited failsafe), flagged in the report's limits. Try other values with `DEADMAN_BRAKE` in `params.hpp`.
4. **Asymmetric AI authority.** AI advice can only add braking, capped at 0.35, and expires after 100 ms.
5. **SLO from a baseline.** Deadline = 3 x p99.9 of a quiet baseline (60 s on the real run), rounded up to 100 us (floor
   500 us). A unit test caught a float boundary bug in the percentile code (99.9/100 x 1000 = 999.0000000000001) that moved
   p99.9 by one rank; fixed before any committed result.
6. **Strict verdicts.** One or two deadline misses make a run `degraded` even when the car stops safely. On a noisy host
   that produces some `degraded` Bulkhead rows; we keep the rule rather than tune it to look better.
7. **Fresh stack per run.** Each gauntlet run restarts the stack in its mode. Without that, a hung thread or a leaked
   600 MB from a previous Monolith fault leaked into the next run (found on the Linux reference).
8. **No silent no-op faults.** Faults that must leave a trace (`expect_detect`) turn into an `error` if nothing happened.
   This was added after a stale-connection bug in the Linux platform layer made injected crashes silently do nothing.
9. **Harness excluded from blast radius.** `chaos`, `telemetry` and `supervisor` are the test rig; their state changes do
   not count against the system under test.
10. **Single shared-memory region.** All services map one region (`/bh_shared`) for rings, heartbeats and registry.
    That is a simplification: on a real system a compromised tenant with write access to it could corrupt telemetry.
    Per-producer regions with read-only mappings, or message passing only, are the fix and are not done.
11. **Supervisor.** A small custom supervisor behind one file; QPLMS/SLM availability is spike V7. F14 (kill the
    supervisor) is not implemented and is reported `unsupported`.
12. **Incident Commander.** Single-shot, no tool loop. Default provider is templated (offline, deterministic); an LLM
    provider can be configured. The citation checker runs in both cases and drops ungrounded sentences.
13. **`on -T` semantics unknown.** Whether `on` execs in place or forks decides pid attribution; the supervisor tracks the
    heartbeat pid to cope with either (spike V6/V7).
14. **Dashboard** is standard-library Python plus one static page (no build step, no third-party JS). A mock guest with a
    permanent `MOCK DATA` banner exists for UI development only.
15. **Not built:** `codriver` (LLM on the guest), F10, aarch64.
