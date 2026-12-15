# Bulkhead - Hackathon Submission Answers

## Elevator Pitch

**Don't take QNX's word for it. Watch it hold.**

A live fault-containment gauntlet for a mixed-criticality, AI-enabled brake-by-wire vehicle computer, designed to run on QNX SDP 8.0 inside QEMU. No hardware needed.

---

## About the Project

### Inspiration

The project was inspired by the critical need for fault containment in mixed-criticality automotive systems. Modern vehicles increasingly combine safety-critical functions (like brake-by-wire) with untrusted components (infotainment, third-party apps) on the same hardware. The question driving this work: **If an AI service crashes, or a tenant goes rogue, does the car stop safely?**

Traditional monolithic architectures where all services run as threads in one process offer no isolation—one fault can take down the entire safety-critical stack. QNX's microkernel architecture with resource managers, message passing, and security policies (secpol) promises fault containment, but seeing is believing. This project builds a live A/B experiment: the same brake-by-wire stack built two ways—**Bulkhead** (one process per service, each in its own security type, restartable by a supervisor) versus **Monolith** (the same code as threads of one process, no security types, no restarts)—and subjects both to a gauntlet of 14 realistic faults while a car approaches a stationary obstacle at 20 m/s with automatic emergency braking (AEB) in the loop.

### What it Does

Bulkhead simulates a brake-by-wire vehicle computer with the following components:

- **simhw**: A resource manager that emulates hardware (1 kHz plant physics, radar/brake/status device nodes, dead-man watchdog)
- **brakectl**: The safety control loop running a plain AEB rule at fixed priority on a dedicated CPU
- **aiperc**: An anytime neural network with 3 early-exit heads, providing advisory braking (can only add braking, never remove it)
- **infotainment**: An untrusted tenant with attack hooks representing third-party apps
- **supervisor**: Spawns services under their security types, monitors heartbeats, implements restart policy
- **telemetry**: Streams structured events at 20 Hz for analysis
- **chaos**: The fault injector that triggers crashes, hangs, leaks, floods, and attacks

The system runs two modes:
- **Bulkhead mode**: Each service is a separate process with its own QNX security type (secpol). If a service fails, the supervisor restarts it.
- **Monolith mode**: The same service code runs as threads of one process with no isolation. One fault takes everything down.

A gauntlet injects faults (SIGKILL the controller, segfault in the AI, memory leaks, CPU hogs, rogue device attachment, tenant opening brake device, stack smashes, etc.) while the car approaches an obstacle. The dashboard shows live telemetry, and a containment report scores each run as `contained`, `degraded`, or `failed` based on stopping margin, deadline misses, and blast radius.

### How We Built It

**Architecture**: The services are written once in C++17 against a platform abstraction layer (`guest/platform/platform.hpp`). Two platform layers implement this interface:
- `plat_linux.cpp`: Unix sockets, for the Linux reference build (development and logic testing)
- `plat_qnx.cpp`: QNX resource managers, message passing with `TimerTimeout`, secpol types, thread affinity, `SCHED_SPORADIC` for CPU budgeting

**Service Code** (shared between both modes):
- `guest/simhw/`: Resource manager implementing `/dev/sim/radar`, `/dev/sim/brake`, `/dev/sim/status`, `/dev/sim/ctl`
- `guest/brakectl/`: Fixed-priority control loop with plain AEB rule, asymmetric arbitration with AI advice
- `guest/aiperc/`: Anytime NN with 3 early-exit heads, CPU budget enforcement
- `guest/infotainment/`: Untrusted tenant with attack hooks
- `guest/supervisor/`: Service lifecycle management, heartbeat watchdog, restart policy
- `guest/chaos/`: Fault injection harness
- `guest/telemetry/`: JSONL event streaming

**Host Tools** (Python 3.10+, no external dependencies):
- `host/bulkhead-gauntlet/`: Orchestrates A/B test matrix, computes verdicts from telemetry logs
- `host/bulkhead-dashboard/`: Real-time web dashboard with live telemetry visualization
- `host/incident-commander/`: Postmortem generator with citation checker (can use LLMs or templated mode)
- `host/bulkhead-report/`: Generates self-contained HTML reports

**Build System**: Makefile with two targets:
- `make linux`: Builds with g++ for the reference build
- `make qnx`: Cross-compiles with `qcc -Vgcc_ntox86_64 -lang-c++` for QNX Neutrino 8.0

**QNX Integration**:
- Resource manager for hardware simulation (`simhw`)
- Message passing between brakectl and aiperc with bounded blocking (`TimerTimeout`)
- Per-service security types defined in `secpol/policy.txt`
- Thread affinity and fixed priorities for the safety loop
- `SCHED_SPORADIC` for AI CPU budget
- Boot customization through `mkqnximage` snippets

**Physics Model**:
- Car dynamics: $a_{cmd} = brake_{applied} \cdot A_{MAX}$ with first-order actuator lag $\tau_{act} = 0.06$ s
- AEB rule: $a_{req} = v_c^2 / (2 \cdot \max(range - R_{SAFE}, 0.5))$
- Initial conditions: $v_0 = 20$ m/s, $gap_0 = 90$ m, obstacle stationary

### Challenges We Ran Into

1. **QNX platform layer written blind**: The QNX layer was written from documentation without access to a compiler or target. Every QNX API call was tagged with a spike (V1-V10) that needed verification. Expected compile errors and semantic fixes on first SDP access.

2. **Security policy unavailable in quickstart image**: The QNX SDP 8.0 QEMU quickstart image had no `/proc/boot/secpol.bin` loaded. This required using `BULKHEAD_NO_SECPOL=1` as a development option. Security policy enforcement, denied access, and `on -T` labels could not be verified in the initial run.

3. **QEMU software emulation**: KVM was unavailable, forcing software emulation which caused frequent deadline misses. This made absolute latency and deadline metrics unsuitable for real-time claims.

4. **Fair A/B experiment design**: Ensuring the comparison is fair required careful design rules:
   - AI is advisory and asymmetric (can add up to 0.35 brake, never remove, expires in 100 ms)
   - Dead-man watchdog is deliberately gentle (0.30 brake, not enough to stop alone)
   - SLO derived from baseline (3 × p99.9) rather than picked
   - Same service code, same physics, same faults in both modes

5. **Traceability requirement**: Every number in reports must be traceable to a committed log. This required a strict event protocol (`docs/PROTOCOL.md`) and a citation checker for AI-generated postmortems.

6. **Two platform layers**: Maintaining feature parity between Linux (for development) and QNX (for target) while keeping the honest distinction that Linux results are explicitly labeled `NOT QNX`.

### Accomplishments We're Proud Of

1. **Linux reference A/B result**: The committed Linux reference run (`reference-linux/index.html`) shows a clear outcome: Monolith crashes the vehicle on F01 (kill controller), F05 (AI segfault), and F12 (stack smash) because one fault takes the whole process. Bulkhead stops the car with positive margin on every supported fault and restarts failed services. A same-seed re-run reproduced the crash/no-crash outcome in 8 of 8 fault-mode pairs.

2. **QNX binaries built and running**: Eight QNX x86_64 binaries were successfully cross-compiled with QNX SDP 8.0 and run in the QNX Neutrino 8 QEMU quickstart guest. The dashboard received a `platform: qnx` hello and recorded guest telemetry.

3. **Observed QNX comparison**: On 2026-12-15, a same-seed F05 comparison was observed:
   - Monolith: exited on signal 11, collision at ~10 m/s
   - Bulkhead: `aiperc` exited on signal 11, supervisor restarted it, vehicle stopped with 5.12 m margin

4. **Complete toolchain**: Full host-side toolchain with gauntlet orchestrator, real-time dashboard, containment report generator, and incident commander with citation checking—all in standard library Python with no external dependencies.

5. **Honest state tracking**: The project explicitly documents what is verified and what is not. The README top table, `docs/SPIKES.md`, and `docs/QNX_EVIDENCE.md` all state the current scope without overclaiming.

6. **Asymmetric AI authority design**: The control thread never waits on the AI. A helper thread sends requests with bounded timeout and publishes results in a lock-free slot. The control thread ignores stale advice and applies `brake = max(brake_rule, min(ai_brake, 0.35))`. A dead or hung AI changes nothing about the stopping outcome.

7. **Self-contained evidence**: The Linux reference report is a single HTML file with all data embedded, viewable offline. Every verdict is traceable to a telemetry log under `runs/`.

### What We Learned

1. **Process isolation matters**: The A/B experiment demonstrates that fault containment is not theoretical—when the same code is run with and without isolation, the safety outcomes differ dramatically.

2. **Asymmetric authority is a powerful safety pattern**: By making the AI advisory only (can add braking, never remove), the system remains safe even if the AI fails, hangs, or gives bad advice.

3. **Dead-man watchdogs need honest parameters**: A failsafe that is too strong would rescue the monolith case and hide the problem; too weak makes every controller death fatal. The 0.30 gentle brake is a stated model parameter, not a hidden rescue.

4. **SLO derivation from baseline is more honest than picking numbers**: Computing the deadline as 3 × p99.9 of a quiet baseline run avoids arbitrary choices and makes the SLO defensible.

5. **Traceability is hard but necessary**: Requiring every number in reports to cite an event ID that exists and supports the claim prevents hallucination and makes results auditable.

6. **Two platform layers enable development**: Having a Linux reference layer allowed building and testing the entire harness, fault catalog, and A/B logic before touching QNX.

7. **QNX capabilities are powerful but require verification**: Resource managers, message passing, secpol, and sporadic scheduling are the right primitives, but each needs a spike to confirm behavior in the target environment.

### What's Next for BulkHead

1. **Complete Day-0 spikes (V1-V10)**: Run `scripts/spikes/spikes.sh all` on a machine with QNX SDP 8.0 and KVM to verify priority ranges, sporadic scheduling, secpol denials, thread affinity, and achievable loop period.

2. **Security policy verification**: Generate and load a secpol policy to verify denied access for F07 (rogue device attach), F08 (tenant opens brake), and F11 (clock setting). If the quickstart image cannot support secpol, document this honestly and drop those faults from the QNX scorecard.

3. **Full QNX gauntlet**: Run the complete A/B fault matrix on QNX with a security-enabled image. Generate a full containment report in `evidence/runs/<date>/`.

4. **Real-time validation**: Run on hardware or KVM (not TCG software emulation) to achieve timing results suitable for real-time claims.

5. **Codelab publication**: Run and fix `docs/CODELAB.md` on SDP, then publish as GitHub Pages or in the repo for the Devpost bonus field.

6. **Supervisor integration**: Evaluate QPLMS or SLM if license-compatible, otherwise continue with the custom supervisor.

---

## Built With

- QNX SDP 8.0
- QNX Neutrino 8.0
- QEMU x86_64
- qcc/q++ toolchain
- QNX resource managers
- Neutrino message passing
- QNX security policy (secpol)
- SCHED_SPORADIC
- Thread affinity and fixed priorities
- mkqnximage boot customization
- C++17
- Python 3.10+
- Apache-2.0 license

---

## What Existed Before

**N/A** - This is a new project created during the submission period.

---

## Category

Automotive & Mobility

---

## Build and Run Instructions

### QNX Version
QNX SDP 8.0, QNX Neutrino 8.0

### Target
QEMU x86_64 (software emulation; KVM recommended for real-time results)

### Toolchain
qcc -Vgcc_ntox86_64 -lang-c++ (QNX SDP 8.0)

### Build Commands

```bash
# Set up QNX environment
source ~/qnx800/qnxsdp-env.sh

# Build QNX binaries
make qnx

# Build QNX image (requires configured guest)
scripts/build-qnx.sh && scripts/make-image.sh

# Run Day-0 spikes
scripts/spikes/spikes.sh all

# Run full gauntlet
scripts/run-gauntlet.sh

# Start dashboard
python3 host/bulkhead-dashboard/server.py --guest $(mkqnximage --getip) --faults host/bulkhead-gauntlet/faults.json
```

### Linux Reference Build (for development/testing)

```bash
make test                 # Run all unit tests
make linux                # Build Linux reference
cd host/bulkhead-gauntlet
python3 -m bulkhead_gauntlet --target linux-ref --build-dir ../../build/linux --baseline-secs 60 --seed 1 \
        --out ../../reference-linux --postmortems --report
```

---

## How the Project Meets the Main Technology Requirement

The project runs on QNX 8.0 inside QEMU and leverages the following QNX products and features:

### QNX SDP 8.0
- Used for cross-compilation with `qcc -Vgcc_ntox86_64 -lang-c++`
- Toolchain version recorded in `build/build-qnx.toolchain.txt`

### QNX Neutrino 8.0 (QEMU Guest)
- Eight binaries run in the QNX Neutrino 8 QEMU quickstart guest
- Platform layer: `guest/platform/plat_qnx.cpp`

### Resource Managers
- `guest/simhw/simhw.cpp` implements a QNX resource manager serving `/dev/sim/radar`, `/dev/sim/brake`, `/dev/sim/status`, `/dev/sim/ctl`
- Uses `resmgr_attach()` for device registration
- Evidence: Dashboard shows `platform: qnx` hello with QNX uname in `evidence/runs/20261215/dashboard/dashboard-20261214T224447Z.jsonl`

### Neutrino Message Passing
- `guest/platform/plat_qnx.cpp` uses `MsgSend()`, `MsgReceive()`, `MsgReply()` for inter-process communication
- Bounded blocking with `TimerTimeout()` to prevent the control thread from waiting on a hung AI service
- Evidence: Message passing implementation in `guest/platform/plat_qnx.cpp`

### QNX Security Policy (secpol)
- Policy definition: `secpol/policy.txt` defines per-service security types (`simhw_t`, `brakectl_t`, `aiperc_t`, `infotainment_t`, etc.)
- Rules for channel connect, device open, and resource manager attachment
- Note: The quickstart image had no secpol loaded, so this run used `BULKHEAD_NO_SECPOL=1`. Security policy enforcement remains unverified pending a security-enabled image.
- Evidence: Policy file at `secpol/policy.txt`

### Thread Affinity and Fixed Priorities
- `guest/platform/plat_qnx.cpp` uses `ThreadCtl(_NTO_TCTL_RUNMASK)` to pin the safety loop to a dedicated CPU
- brakectl runs at FIFO priority 60 on the last vCPU with `mlockall()`
- Evidence: Priority and CPU assignments in `docs/ARCHITECTURE.md` table

### SCHED_SPORADIC
- `guest/platform/plat_qnx.cpp` uses `SCHED_SPORADIC` for AI CPU budget enforcement
- Note: This feature requires spike V4 verification
- Evidence: Sporadic scheduling code in `guest/platform/plat_qnx.cpp`

### mkqnximage Boot Customization
- Image snippets in `build/qnx-image/qemu/local/snippets/` for boot files, data files, and system configuration
- Custom startup scripts and service deployment
- Evidence: Snippet files in `build/qnx-image/qemu/local/snippets/`

### Observed QNX Evidence
- Dashboard received `platform: qnx` hello with `QNX qnxqemu 8.0.0 ... x86pc`
- Raw telemetry log: `evidence/runs/20261215/dashboard/dashboard-20261214T224447Z.jsonl`
- Narrated walkthrough video: `submission/Bulkhead_QNX_walkthrough.mp4`
- Process isolation and restart observed on F05 (AI segfault)

---

## AI Tools Leveraged

### Incident Commander (Optional LLM Integration)
The project includes an Incident Commander (`host/incident-commander/`) that can generate postmortems for each fault run. This component has two modes:

1. **Templated mode (default)**: Uses deterministic templates, no external AI service. This is the default and requires no API keys.

2. **LLM mode (optional)**: Can be configured to use Anthropic Claude or OpenAI-compatible APIs for postmortem generation. When enabled:
   - Every sentence must cite event IDs that exist in the telemetry log
   - A citation checker (`checker.py`) validates that every cited ID exists and supports the numbers/process names in the sentence
   - Invalid sentences are dropped and listed under `rejected`
   - This prevents hallucination and ensures traceability

**Note**: The default offline mode uses templates, not an LLM. The LLM mode is optional and was not used for the committed results. The citation checker runs in both modes.

### Training Pipeline
The project includes a training pipeline (`host/training/`) for the neural network, but this is standard ML training (not generative AI) and uses standard Python ML libraries.

**Summary**: The project optionally leverages LLMs for postmortem analysis with strict citation checking, but the default mode is templated and offline. No AI tools were used to generate the service code, architecture, or core logic.
