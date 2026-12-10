# secpol notes

`policy.txt` holds only the Bulkhead types and rules. **It is unverified** until spike V6 passes on a real QNX 8.0 image.

How the QNX 8.0 docs describe the workflow (see the "Secpol and policy options" page for `mkqnximage`):

- `mkqnximage --secpol=secure --policy=<file>` compiles a textual policy into the image and pushes it first thing at
  boot. With `secure` you must give a policy or the system does not boot.
- `mkqnximage --secpol=open` runs with policy *generation*: processes are unconstrained and the generated policy and
  config land in `/data/var/secpol`. The docs say to review a generated policy, not to apply it blindly.
- Compile by hand: `secpolcompile -o secpol.bin policy.txt`. Start a process under a type: `on -T <type> <program>`.

## Plan for Day 0 (V6)

1. Boot an image with `--secpol=open`, run the Bulkhead stack once so the generator records what it touches, and keep
   the generated policy as `evidence/secpol/generated-base.txt` (do not edit the generator output in place).
2. Build `secpol/merged.txt` = generated base for the system services + `policy.txt`. Remove any generated rules that
   would give `infotainment_t` or `rogue_t` a path to `simhw_t` or `brakectl_t`.
3. Rebuild with `--secpol=secure --policy=secpol/merged.txt`, run `scripts/spikes/spikes.sh v6`, and save the denial
   output (how denials surface: slog2, `secpolmonitor`, or only errno) under `evidence/secpol/`.
4. Replace the "UNVERIFIED" banner in `policy.txt` with the date and the SDP build once, and only once, it passes.

If V6 cannot be made to work in time: run the same stack with Linux-style isolation limits (rlimits, separate
processes, the dead-man), say so plainly in the README, and drop F07, F08 and F11 from the QNX scorecard instead of
claiming them. The report already marks faults that need a missing capability as `unsupported`.
