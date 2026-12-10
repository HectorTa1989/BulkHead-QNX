# Where Bulkhead uses QNX, and what is actually verified

State legend: **Drafted** = code written against the QNX API, never compiled on QNX. **Verified** = built and run on QNX
with committed output. Today every row is *Drafted*; the Evidence column is filled in only from real QNX runs.

| QNX feature | Where | State | Committed evidence |
|---|---|---|---|
| Resource managers (`resmgr_attach`, `iofunc`, dispatch): the "hardware" is a set of `/dev/sim/*` nodes | `guest/platform/plat_qnx.cpp: dev_serve`, `guest/simhw/simhw.cpp` | Drafted | pending (V1, V2) |
| Message passing (`ChannelCreate`, `MsgReceive`, `MsgReply`, `ConnectAttach`, `MsgSend`) between services | `plat_qnx.cpp: SvcServer, SvcClient` | Drafted | pending |
| Bounded blocking: `TimerTimeout` on send/reply states so a hung server cannot stall the safety loop | `plat_qnx.cpp: arm_timeout, dev_read/dev_write, SvcClient::call` | Drafted | pending (V5) |
| Microkernel isolation: one process per service, supervisor restart, A/B against a threads-in-one-process build | `guest/supervisor/`, `guest/monolith/` | Logic verified on Linux reference only | `reference-linux/` (NOT QNX) |
| secpol: a type per service; `allow_attach`; `allow ... : channel connect;` (F07, F08) | `secpol/policy.txt`, `plat_qnx.cpp: dev_try_attach, SvcClient::call`, `spawn` (`on -T`) | Drafted, policy unverified | pending (V6): `evidence/secpol/` |
| Fixed-priority safety loop on its own CPU: `SCHED_FIFO`, `ThreadCtl(_NTO_TCTL_RUNMASK)`, `mlockall` | `plat_qnx.cpp: rt_setup, set_thread_prio` | Drafted | pending (V3, V5, V8) |
| `SCHED_SPORADIC` CPU budget for the AI service | `plat_qnx.cpp: set_budget_pct`, `guest/aiperc/aiperc.cpp` | Drafted | pending (V4) |
| Resource limits (address space, process count) for tenants | `plat_qnx.cpp: spawn` (`SpawnLimits`) | Drafted | pending |
| Boot customisation through `mkqnximage` snippets | `image/local/snippets/*.in`, `scripts/make-image.sh` | Drafted, snippet syntax unverified | pending (V1) |
| Supervisor: custom (QPLMS/SLM checked in V7) | `guest/supervisor/supervisor.cpp` | Logic verified on Linux reference only | `reference-linux/` |

Rule for this table: a row becomes *Verified* only when a log produced on QNX is committed under `evidence/` and linked in
the last column. Linux reference output is never accepted as evidence for a QNX row.
