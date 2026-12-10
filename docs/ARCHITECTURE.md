# Architecture

Wire contract between guest and host tools: `docs/PROTOCOL.md` (single source of truth). This page explains the design.

## Processes (Bulkhead mode)

| Process | Role | Criticality | Priority / CPU | Isolation |
|---|---|---|---|---|
| `simhw` | The "hardware": 1 kHz plant, radar/brake/status/ctl device nodes (resource manager on QNX), dead-man watchdog | Safety | FIFO 58 | secpol `simhw_t`, only server of `/dev/sim/*` |
| `brakectl` | Control loop (5 ms default): reads radar, runs the plain AEB rule, arbitrates with AI advice, writes brake | Safety | FIFO 60, pinned to the last vCPU, `mlockall` | `brakectl_t` |
| `aiperc` | Anytime neural risk estimator (3 early-exit heads), CPU budget (sporadic on QNX, emulated on Linux) | Important, advisory | 20 (5 when budget spent) | `aiperc_t`, address-space limit |
| `infotainment` | Untrusted tenant with attack hooks | Untrusted | 10 | `infotainment_t`, no path to `simhw_t` or `brakectl_t`, process limit |
| `supervisor` | Spawns services under their types, heartbeat watchdog, restart policy, TCP control (7701) | Harness | 63 | `supervisor_t` |
| `telemetry` | JSONL stream (7700): ticks at 20 Hz, processes, events | Harness | 30 | `telemetry_t` |
| `chaos` | Fault injector; spawns `rogue` for F07 | Harness | 40 | `chaos_t`, `rogue_t` |

Monolith mode runs `brakectl`, `aiperc` and `infotainment` as threads of one `monolith` process built from the same
source files (`BH_NO_MAIN`), with no secpol types and no restarts of that process. `simhw`, `telemetry`, `chaos` and
`supervisor` are identical in both modes so only the thing under test changes.

## The control loop and why it cannot be stalled by the AI

`brakectl`'s control thread never waits on `aiperc`. A helper thread sends advice requests with a bounded timeout
(`TimerTimeout` on QNX) and publishes the answer in a lock-free sequence-numbered slot; the control thread reads the
slot, ignores advice older than 100 ms, and applies `brake = max(brake_rule, min(ai_brake, 0.35))`. The AI can add
braking, never remove it, and a dead or hung AI changes nothing about the stopping outcome (`ai_timeout` events record
it). The plain rule is the independent checker; it includes a hold clause so the car does not creep into the obstacle.

## Dead-man watchdog

`simhw` applies a failsafe brake of 0.30 if no brake write arrives for 150 ms and releases it when writes resume.
The value is deliberately gentle (comfort-limited), so a dead controller is *not* silently rescued: this is a model
parameter, listed under "limits" in the report, and `docs/DECISIONS.md` records the sensitivity.

## Evidence flow

`chaos` and the services write events into shared rings; `telemetry` assigns strictly increasing ids (`E000123`) and streams
them. The gauntlet records the stream per run (`runs/<stamp>/<run>.telemetry.jsonl`), computes metrics and the verdict
from the recording only (`metrics.py`), and writes `results.json`. The Incident Commander writes postmortems whose every
sentence must cite event ids that exist and support its numbers and names (`checker.py`); the report and the dashboard
display those. Every number in a report is traceable to a recorded log.

## Two platform layers

`guest/platform/platform.hpp` is the only interface the services use. `plat_linux.cpp` (Unix sockets, reference build)
and `plat_qnx.cpp` (resource managers, message passing, `secpol`, runmask, sporadic) implement it. The QNX layer is a
first draft; see `docs/SPIKES.md`.
