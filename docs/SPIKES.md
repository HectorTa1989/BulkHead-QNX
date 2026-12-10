# Day-0 spikes (V1..V10)

Nothing below has been run on QNX yet. Run `scripts/spikes/spikes.sh all` on the Ubuntu + SDP 8.0 + KVM host, paste the
findings into the **Result** column and commit the raw output (`evidence/`). If a spike fails, write the failure here and take
the fallback; do not stall.

| # | Question | How | Evidence file | Result | Fallback |
|---|---|---|---|---|---|
| V1 | Licence, SDP 8.0, `mkqnximage` x86_64 boots headless, ssh works | `scripts/make-image.sh`, `spikes.sh v1` | `evidence/boot/v1-boot.txt` | PENDING | TCG without KVM at a 100-200 Hz loop; relax the SLO |
| V2 | `qcc -Vgcc_ntox86_64 -lang-c++` compiles C++17 and runs on the guest; record toolchain version | `spikes.sh v2`, then `scripts/build-qnx.sh` | `evidence/spikes/v2-*.txt` | PENDING | fix `plat_qnx.cpp` compile errors (never compiled) |
| V3 | Which priority range / privilege is needed for the safety band; how a tenant is prevented from raising priority; procmgr abilities | `spikes.sh v3` (root and unprivileged) | `evidence/spikes/v3-priority.txt` | PENDING | rlimit and uid separation only; mark F02 unsupported |
| V4 | `SCHED_SPORADIC` works under this image (budget and replenishment constraints) | `spikes.sh v4` | `evidence/spikes/v4-sporadic.txt` | PENDING | emulate the budget in `aiperc` (as the Linux reference does) and say so |
| V5 | `ThreadCtl(_NTO_TCTL_RUNMASK)` pins the safety loop; `mlockall`; `TimerTimeout` bounds `MsgSend` to a hung server | `spikes.sh v5` | `evidence/spikes/v5-runmask-timeout.txt` | PENDING | helper-thread pattern already keeps the control thread unblocked |
| V6 | secpol end to end: generate, compile, push, run under a type; **denied** `ConnectAttach` and **denied** `resmgr_attach`; how denials surface | `secpol/README.md`, `spikes.sh v6` | `evidence/secpol/v6-denials.txt` | PENDING | chaos logs the errno of each denied call; drop F07/F08/F11 from the QNX scorecard if secpol cannot be made to work |
| V7 | Supervisor: QPLMS if present and licence-compatible, else SLM, else the custom supervisor | `spikes.sh v7` | `evidence/spikes/v7-supervisors.txt` | PENDING | custom supervisor (already written, `guest/supervisor/`) |
| V8 | Achievable loop period (target 2 ms, default 5 ms) and quiet-baseline jitter | `spikes.sh v8` | `evidence/spikes/v8-jitter.txt` | PENDING | stay at 5 ms |
| V9 | Optional: `llama.cpp` on QNX 8.0 for a `codriver` stretch | not started | - | SKIPPED (not built) | none needed |
| V10 | `-smp 1 -icount` variant | out of scope (belongs to another project) | - | SKIPPED | - |

## Open questions the code is waiting on

1. Does `on -T <type> <program>` exec in place (pid stays) or fork and wait? The supervisor tracks the heartbeat pid so it
   copes with both, but the answer decides how `proc_exit` is attributed (`plat_qnx.cpp: spawn`).
2. Does `_RESMGR_FLAG_BEFORE` do what `dev_try_attach` assumes when two servers want the same prefix (F07)?
3. Do secpol denials reach slog2, a monitor tool, or only the caller's errno? The dashboard's red arcs are driven by the
   `denial` events that `chaos` emits from the errno, so this decides how much *kernel-side* evidence there is.
4. Is the mkifs attribute syntax in `image/local/snippets/system_files.custom.bulkhead.in` right, and does mkqnximage pick
   up the rendered snippet names?
