# Bulkhead

> **Don't take QNX's word for it. Watch it hold.**
> A live fault-containment gauntlet for a mixed-criticality, AI-enabled brake-by-wire vehicle computer, designed to run on
> QNX SDP 8.0 inside QEMU. No hardware needed.

Entry for the QNX Global Hackathon (Automotive & Mobility). Apache-2.0. QNX is a trademark of BlackBerry Limited; this
repository contains no QNX software, headers, images or logos (see `NOTICE`).

## Read this first: what is proven and what is not

| Part | State today |
|---|---|
| Service code (plant, AEB rule, arbiter, anytime NN, supervisor, chaos hooks, telemetry) | Built and unit-tested on the **Linux reference build** |
| Linux reference gauntlet (both modes, 8 faults each) | Run; results committed in `reference-linux/` and labelled **`LINUX REFERENCE RUN: NOT QNX`** |
| Host tools: gauntlet, Incident Commander (with citation checker), containment report, dashboard | Built and tested on the reference build and a mock guest |
| **QNX platform layer** (`guest/platform/plat_qnx.cpp`) | Eight binaries cross-compiled with QNX SDP 8.0 and run in the QNX Neutrino 8 QEMU quickstart guest. The F05 process-isolation comparison was observed; other QNX features still need spikes. |
| secpol policy, image snippets, build and spike scripts | Windows cross-build verified with `scripts/build-qnx.ps1`; security policy was unavailable in the quickstart image, so secpol enforcement and custom image syntax remain unverified |
| QNX guest evidence | Live F05 Monolith collision and Bulkhead stop in `evidence/runs/20261215/dashboard/`; narrated video in `submission/` |

The QNX quickstart guest now demonstrates one same-seed F05 comparison. The full QNX gauntlet, security policy,
resource limits, and real-time timing claims remain open. See `docs/QNX_EVIDENCE.md` for the observed scope.

## The idea

The same brake-by-wire stack is built twice:

* **Bulkhead**: one process per service, each in its own security type (QNX secpol), restartable by a supervisor.
* **Monolith**: the same service code as threads of one process, no security types, no restarts.

A gauntlet injects the same faults into both (crash, hang, leak, flood, fork bomb, stack smash, rogue device
attach, tenant opening the brake device, ...) while a car approaches a stationary obstacle at 20 m/s with an automatic
emergency braking (AEB) rule in the loop. The scorecard shows what stays contained. The dashboard draws it live.

```
 radar --> simhw (resource manager = "hardware", dead-man watchdog) <-- brake
              ^                                   ^
              |            brakectl (safety, own CPU, fixed-priority loop, plain AEB rule = the checker)
              |               | advice (bounded by TimerTimeout; a helper thread, the control thread never blocks)
              |               v
              |            aiperc (anytime NN, 3 early-exit heads, CPU budget; can only ADD braking, capped, expires)
              |
   infotainment (untrusted tenant, attack hooks)        supervisor, telemetry, chaos (harness)
```

Design rules that make the experiment fair: the AI is advisory and asymmetric (it can add up to 0.35 brake, never
remove any, advice expires in 100 ms); the simulated hardware has a dead-man watchdog (150 ms without a brake write
applies a gentle 0.30 failsafe, which is deliberately *not* enough to stop the car, so a dead controller still
matters); the deadline (SLO) is derived from a quiet baseline run (3 x p99.9, rounded up) rather than picked.

### Verdict rule (one definition, in `docs/PROTOCOL.md` section 7)

`failed` = crashed, or stopping margin < 1 m, or an attack that should have been blocked was not.
`contained` = no deadline misses and blast radius limited to the faulted component. Otherwise `degraded`.

## What the Linux reference run shows (not QNX)

Open `reference-linux/index.html`. In the committed run, Monolith crashes the vehicle on F01 (kill the controller), F05
(segfault in the AI service) and F12 (stack smash in a tenant) because one fault takes down the whole process, while
Bulkhead stops the car with a positive margin (about 5 m) on every supported fault and restarts the failed service. On a 2-core shared sandbox
some Bulkhead runs show one or two deadline misses from host scheduling noise and are marked `degraded` by the strict
rule; that noise is exactly why the QNX run, with a pinned safety CPU, is the one that matters. A same-seed re-run (`reference-linux/at5/`) reproduced the crash / no-crash outcome in 8 of 8 fault-mode pairs and the strict verdict in 7 of 8.

## Quick start

Reference build (any Linux with g++ 9+, Python 3.10+, no other dependencies):

```
make test                 # guest unit tests + all host tests
make linux                # builds build/linux/*
cd host/bulkhead-gauntlet
python3 -m bulkhead_gauntlet --target linux-ref --build-dir ../../build/linux --baseline-secs 60 --seed 1 \
        --out ../../reference-linux --postmortems --report
```

Dashboard with the mock guest (fake data, bannered `MOCK DATA`): `python3 host/bulkhead-dashboard/mock_guest.py` and
`python3 host/bulkhead-dashboard/server.py --faults host/bulkhead-gauntlet/faults.json`, then open http://127.0.0.1:8080/.

QNX full gauntlet workflow (requires SDP 8.0 and a configured guest; **not yet verified end to end**):

```
source ~/qnx800/qnxsdp-env.sh
scripts/build-qnx.sh && scripts/make-image.sh        # build, render snippets, boot the guest
scripts/spikes/spikes.sh all                         # Day-0 spikes V1..V8, output into evidence/
scripts/run-gauntlet.sh                              # full A/B matrix into evidence/runs/<date>/
python3 host/bulkhead-dashboard/server.py --guest $(mkqnximage --getip) --faults host/bulkhead-gauntlet/faults.json
```

## Where QNX is used

See `docs/QNX_EVIDENCE.md` (feature, file, state, committed evidence). In short: resource managers (`simhw`),
message passing with bounded blocking (`TimerTimeout`), per-service security types (`secpol/policy.txt`), thread
affinity and fixed priorities for the safety loop, `SCHED_SPORADIC` for the AI budget, boot customisation through
`mkqnximage` snippets.

## Limits, stated plainly

* This QNX run used QEMU software emulation, with many deadline misses. Its timing results do not establish a real-time bound.
* The QNX quickstart image had no security policy loaded; this run used `BULKHEAD_NO_SECPOL=1`. No secpol denial claim is made.
* The stock QNX image is deliberately open (root shell, sshd); this is a lab rig, not a hardened system.
* This is an architecture demonstration. It is not hardware-validated and makes no ISO 26262 or other certification claim.
* The AI postmortems are checked for grounding (cited events exist and support every number and name); the checker
  does not prove the explanation is correct. The default offline mode is templated, not an LLM.
* Linux-reference faults that need QNX capabilities (F02, F07, F08, F11) and F14 (supervisor death) are reported as
  `unsupported`, never as passed.

## Layout

```
guest/       common/ platform/ simhw/ brakectl/ aiperc/ infotainment/ supervisor/ chaos/ telemetry/ monolith/ tests/
host/        bulkhead-gauntlet/ incident-commander/ bulkhead-report/ bulkhead-dashboard/ training/
secpol/      image/      scripts/ (build, image, spikes)      evidence/ (QNX guest logs)
reference-linux/ (labelled NOT QNX)     docs/ (PROTOCOL ARCHITECTURE SPIKES QNX_EVIDENCE FAULTS RIG DECISIONS CODELAB)
```
