# Bulkhead wire contract (proto v1)

This file is the single source of truth for every interface between the guest (QNX 8.0, or the Linux reference
build) and the host tools. Host tools and guest code are written against **this document**, not against each other.

Conventions: all JSON is UTF-8, one object per line (JSON Lines) on TCP streams. Times: `ts_ms` is the guest
`CLOCK_MONOTONIC` in milliseconds; `t_s` is scenario time in seconds since `start` (null before start).
Units: metres, seconds, m/s, m/s². Never invent fields; unknown fields must be ignored by readers.

## 1. Topology

```
                host (Ubuntu)                                   guest (QNX 8.0 x86_64 in QEMU, or Linux reference)
  bulkhead-gauntlet ──TCP 7701 control──────────────────────▶ supervisor
  bulkhead-dashboard ◀─TCP 7700 telemetry (JSONL)────────────  telemetry ◀─shm rings─ brakectl, aiperc, simhw, ...
                                                                 supervisor ─spawn/watch─▶ simhw brakectl aiperc infotainment chaos telemetry
                                         brakectl ─/dev/sim/radar,brake─▶ simhw (resource manager = "hardware")
                                         brakectl ─message passing─▶ aiperc  (advisory risk, bounded by timeouts)
                                         chaos ─attack/fault hooks─▶ aiperc, infotainment ; chaos spawns `rogue` (same binary, --rogue)
```

Process names (fixed, used in every message): `simhw brakectl aiperc infotainment supervisor chaos telemetry`
and, in Monolith mode only, `monolith` (which contains the threads `brakectl`, `aiperc`, `infotainment`).
`rogue` is a short-lived attacker spawned by `chaos`.

Modes: `bulkhead` (one process per service, own secpol type on QNX, supervisor restarts) and `monolith`
(`brakectl`+`aiperc`+`infotainment` are threads of one process, no secpol types, **no supervisor restarts** of that
process). `simhw`, `telemetry`, `chaos`, `supervisor` are harness/hardware and run identically in both modes.

Ports: telemetry stream **7700**, control **7701** (both TCP on the guest IP; on QNX/QEMU that IP comes from
`mkqnximage --getip`, on the Linux reference it is 127.0.0.1).

## 2. Plant and controller parameters (`guest/common/params.hpp` mirrors these)

| Symbol | Value | Meaning |
|---|---|---|
| `A_MAX` | 8.0 m/s² | full-brake deceleration |
| `TAU_ACT` | 0.06 s | first-order actuator lag |
| `V0` | 20.0 m/s | initial car speed |
| `GAP0` | 90.0 m | initial distance to the stationary obstacle |
| `OBS_V` | 0.0 m/s | obstacle speed |
| `R_SAFE` | 5.0 m | AEB target stop distance |
| `LOOP_PERIOD_US` | 5000 (target 2000) | brakectl period |
| `DEADMAN_MS` | 150 | simhw applies failsafe if no brake write for this long |
| `DEADMAN_BRAKE` | 0.30 | failsafe brake level (comfort-limited, not an emergency stop) |
| radar noise | σ=0.2 m range, σ=0.1 m/s closing speed, seeded | |
| `AI_CAP` | 0.35 | AI advice can never command more than this brake level |
| `AI_STALE_MS` | 100 | advice older than this is ignored |

Physics: `a_cmd = brake_applied·A_MAX`; `d(brake_applied)/dt = (brake_cmd − brake_applied)/TAU_ACT`; the car cannot
go backwards (`v = max(v,0)`). Crash: `gap ≤ 0` (car position ≥ obstacle position). Stopped: `v < 0.05` and `gap > 0`.

AEB rule (the independent "checker", pure function, no AI): with `vc = max(closing,0)`,
`a_req = vc² / (2·max(range − R_SAFE, 0.5))`. `brake_rule = 0` if `a_req < 0.45·A_MAX`; else
`clamp(1.15·a_req/A_MAX, 0.5, 1.0)`; and `1.0` if `a_req ≥ 0.75·A_MAX`, or if `range − R_SAFE < 0.5` while `vc > 0.2`
(inside the safety distance and still closing: brake hard until stopped).
Arbitration (**asymmetric authority**): `brake = max(brake_rule, min(ai_brake, AI_CAP))` where
`ai_brake = clamp((risk − 0.5)·2, 0, 1)` and only if the advice is fresh. AI can add braking, never remove it.

AI risk label (training target): `risk_true = clamp( (vc² / (2·max(range,0.5))) / A_MAX , 0, 1 )`.
NN input features (normalised): `range/100, own_v/30, vc/30`.

## 3. Devices (simhw)

Paths (resource manager on QNX; per-path Unix socket under `$BULKHEAD_RUN/dev/sim/` on the Linux reference):
`/dev/sim/radar` (read, returns one `RadarFrame`), `/dev/sim/brake` (write one `BrakeCmd`),
`/dev/sim/status` (read, one `StatusFrame`), `/dev/sim/ctl` (write one `CtlCmd`; supervisor/telemetry only).
Binary structs are little-endian, packed, defined in `guest/common/proto.hpp`.

## 4. Telemetry stream (guest → host, TCP 7700, JSON Lines)

On connect the server sends one `hello` then streams. Message type is field `t`.

```json
{"t":"hello","proto":1,"platform":"qnx|linux-ref","uname":"QNX bulkhead 8.0.0 ...","mode":"bulkhead","loop_period_us":5000,"deadline_us":2500,"build":"git-sha-or-dev"}
```

`tick` every 50 ms:
```json
{"t":"tick","seq":123,"ts_ms":123456,"phase":"idle|ready|running|stopped|crashed","t_s":3.55,
 "car":{"x":71.0,"v":18.2,"a":-0.1},"obs":{"x":90.0,"v":0.0},"gap":19.0,
 "brake":{"cmd":0.4,"applied":0.38,"src":"brakectl|deadman|other|none","writers":1},
 "loop":{"n":10,"lat_us":[812,790,805],"p50_us":805,"p99_us":812,"max_us":812,"misses":0,"deadline_us":2500,"period_us":5000},
 "ai":{"state":"ok|stale|none","stage":3,"risk":0.12,"age_ms":18,"budget_pct":100},
 "wd":{"deadman_ms_left":120,"tripped":false}}
```
`loop.lat_us` holds the **response time of every brakectl iteration completed in the window** (release time → brake
write complete; max 64 samples, the largest ones kept if more). `misses` counts iterations with response time >
`deadline_us` **plus** missed releases (a period with no completed iteration counts as one miss).
`gap` may be negative after a crash. `src` is who wrote the brake value currently applied.

`procs` at 2 Hz and on any change:
```json
{"t":"procs","mode":"bulkhead","procs":[{"name":"brakectl","pid":512,"state":"up","restarts":0,"type":"brakectl_t","prio":60,"cpu":3}]}
```
`state` ∈ `starting|up|down|hung|restarting|disabled`. `type` is the secpol type (null on Linux/monolith).

`event` (structured facts; the **only** input to the Incident Commander):
```json
{"t":"event","id":"E000123","ts_ms":123456,"t_s":3.2,"src":"supervisor","kind":"proc_exit","proc":"aiperc","sev":"info|warn|crit","msg":"aiperc exited on signal 11","detail":{"pid":123,"signal":11}}
```
`id` is `E` + 6 digits, assigned by `telemetry`, strictly increasing within a guest boot, never reused.
`kind` values: `scenario_reset scenario_start scenario_end mode_set slo_set proc_start proc_ready proc_exit
proc_hung proc_kill proc_restart_scheduled proc_giveup fault_arm fault_start fault_end denial attack_success
deadline_miss ai_timeout ai_recovered deadman_trip deadman_release brake_override alloc_fail crash stopped`.
`denial` detail: `{"op":"open|resmgr_attach|connect|setclock|spawn","path":"/dev/sim/brake","errno":1,"errstr":"EPERM","from":"infotainment","to":"simhw","rule_hint":"allow infotainment_t simhw_t : channel connect;"}`.
`scenario_end` detail: `{"outcome":"stopped|crashed|timeout","final_gap_m":6.1,"min_gap_m":6.1,"final_v":0.0}`.
`deadline_miss` is emitted at most once per 50 ms window: `{"n":3,"max_us":4100}`.

`scenario` echoes phase transitions: `{"t":"scenario","phase":"ready|running|stopped|crashed|idle","seed":1,"fault":"F06|null"}`.

## 5. Control channel (host → guest, TCP 7701, JSON Lines request/response)

Every request has `cmd`; every response has `ok` (and `err` when false). One response per request, in order.

| cmd | fields | effect |
|---|---|---|
| `hello` | | `{ok,proto,mode,platform,uname,loop_period_us,deadline_us,build}` |
| `set_mode` | `mode` | (re)starts the stack in that mode; returns when all services are `up` (timeout 30 s) |
| `set_slo` | `deadline_us` | sets the deadline used for miss accounting; emits `slo_set` |
| `scenario` | `kind: "approach"|"cruise"`, `seed`, optional `v0`, `gap0` | configures the next reset. `cruise` has no obstacle (used for the 60 s baseline) |
| `reset` | | resets plant to the configured initial state, phase `ready`, car frozen; clears armed faults; restarts any service that is down |
| `start` | | releases the car (`phase=running`, `t_s=0`) |
| `inject` | `fault` (`F01`…`F14`), `at_s` (float, default 1.0), `when` (`time` or `brake_onset`), `p0..p3` (integers, fault-specific, e.g. F04 `p0` = leak cap in MB) | arms the fault; `chaos` triggers it relative to `start` |
| `status` | | `{ok,phase,mode,procs,deadline_us}` |
| `ai_budget` | `pct` (1..100) | sets aiperc's CPU budget in percent (QNX: SCHED_SPORADIC; Linux ref: emulated) |
| `shutdown` | | stops everything |

## 6. Fault catalog

Machine-readable: `host/bulkhead-gauntlet/faults.json`. Human: `docs/FAULTS.md`. Fault ids F01…F14 as in the build
prompt. Each fault entry has `id,name,target,priority,requires,inject_default`. `requires` may include
`"secpol"` (only meaningful on QNX); a run of such a fault on a target without it has `status:"unsupported"`.

## 7. results.json (`bulkhead.results/1`)

```json
{"schema":"bulkhead.results/1","generated":"2026-12-12T10:00:00Z",
 "label":"QNX 8.0 x86_64 in QEMU  |  or  |  LINUX REFERENCE RUN: NOT QNX",
 "platform":{"kind":"qnx|linux-ref","uname":"...","qemu":"...","sdp":"...","qcc":"..."},
 "slo":{"deadline_us":2500,"method":"3 x p99.9 of the quiet baseline, rounded up to 100 us",
        "baseline":{"duration_s":60,"n":12000,"p50_us":800,"p99_us":900,"p999_us":1000,"max_us":1200}},
 "scenario":{"kind":"approach","v0":20.0,"gap0":90.0,"a_max":8.0,"r_safe":5.0,"loop_period_us":5000},
 "seed":1,
 "runs":[{"run_id":"bulkhead-F06-seed1","mode":"bulkhead","fault":"F06","status":"ok|unsupported|error",
          "unsupported_reason":null,"verdict":"contained|degraded|failed|n/a","verdict_reasons":["..."],
          "metrics":{"deadline_misses":0,"worst_latency_us":1100,"worst_latency_x_slo":0.44,"crashed":false,
                     "stopping_margin_m":6.1,"time_to_detect_ms":null,"mttr_ms":null,
                     "blast_radius":["aiperc"],"denials":0,"attack_successes":0},
          "event_ids":["E000010","E000011"],
          "evidence":{"telemetry":"runs/20261212T100000Z/bulkhead-F06-seed1.telemetry.jsonl"},
          "notes":""}]}
```
`stopping_margin_m` is the final gap if stopped (null if crashed). `time_to_detect_ms` = first
`proc_exit|proc_hung|ai_timeout|denial|deadman_trip` attributable to the fault minus `fault_start`.
`mttr_ms` = from `fault_start` until the affected process is `proc_ready` again (null if none or never).
`blast_radius` = processes other than the fault's declared target whose state changed, **plus** the target; for a
Monolith run a death of `monolith` lists `brakectl, aiperc, infotainment`.

**Verdict rule (single definition, used by gauntlet and report):**
- `failed` if `crashed`, or `stopping_margin_m < 1.0`, or `attack_successes > 0` (an attack the kernel was supposed to block was NOT blocked: isolation breached even if the car did not crash).
- else `contained` if `deadline_misses == 0` and `blast_radius ⊆ {target}`.
- else `degraded` (safety goal met but with misses or wider blast radius; reasons must say which).
- `n/a` for `unsupported` runs.

## 8. Incident Commander I/O

Input: the run's `event` lines (JSONL) and its `metrics`. Output `postmortem.json`:
`{"run_id":"..","provider":"templated|anthropic|openai-compatible","model":"..","sentences":[{"text":"...","cites":["E000010"]}],
 "rejected":[{"text":"...","reason":"unknown id E999|no supporting field|no citation"}],"checker":{"ok":true,"checked":7}}`.
A sentence is valid only if it has ≥1 citation, every cited id exists in the input, and every number/process name
in the sentence appears in a cited event (`msg`, `proc`, `kind`, `detail`) or in the run metrics. Invalid
sentences are dropped and listed under `rejected`.

## 9. Evidence rules

- Real QNX runs: `evidence/runs/<UTC date>/…`, `evidence/boot/`, `evidence/secpol/`. Only output of real QNX runs
  may be placed here.
- Linux reference runs: `reference-linux/` only, and every artefact carries the label `LINUX REFERENCE RUN: NOT QNX`.
- No file under `report/` or in the README may contain numbers that are not traceable to a committed run log.
