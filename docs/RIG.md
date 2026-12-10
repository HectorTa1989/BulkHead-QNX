# Quiet rig (optional): reduce host jitter

Goal: make the QNX guest's measured jitter reflect the guest, not the host. All "after" numbers below are **PENDING**: fill
them from real runs of `scripts/spikes/spikes.sh v8`, never from estimates.

1. Give the guest 4+ vCPUs (`--cpu=4`); the safety loop pins itself to the last one.
2. Pin the QEMU vCPU threads to isolated host cores (`taskset -pc <cores> <tid>` for each vCPU thread; isolate with
   `isolcpus=` on the host kernel command line if you can reboot).
3. Run QEMU under a real-time class (`chrt -f 20 <pid>`), with the host CPU governor on `performance`.
4. Stop noisy host services during the recorded run.

| Setting | V8 wake latency p99.9 / max (5 ms period) |
|---|---|
| default | PENDING |
| quiet rig | PENDING |
