# What is left, in order (deadline: Dec 15 2026 2:00 PM EST = Dec 16 02:00 Bangkok; aim to submit by Dec 15 ~18:00 Bangkok)

The Linux-reference side is finished. Everything below needs a machine with **your own QNX SDP 8.0** (Ubuntu x86_64, KVM).

1. **Create the public GitHub repo, push this tree** (Apache-2.0, `LICENSE` is detected). `git remote add origin ...; git push -u origin main`.
2. **Day-0 spikes** (about half a day): `source ~/qnx800/qnxsdp-env.sh && scripts/build-qnx.sh`. Expect compile errors in
   `guest/platform/plat_qnx.cpp` (never compiled): fix them, then `scripts/make-image.sh`, then `scripts/spikes/spikes.sh all`.
   Paste results into `docs/SPIKES.md`, commit `evidence/`.
3. **secpol (V6)**: follow `secpol/README.md` (generate a base policy with `--secpol=open`, merge, rebuild with `--secpol=secure`).
   Goal: real denial output for F07/F08 in `evidence/secpol/`. If it cannot be done, drop F07/F08/F11 from the QNX scorecard and say so.
4. **First QNX gauntlet**: `scripts/run-gauntlet.sh`. Look at `evidence/runs/<date>/index.html`. If the Monolith does not
   visibly fail on at least three faults, that is the honest result: report it. Tune only documented model parameters
   (dead-man level, loop period) and record each change in `docs/DECISIONS.md`.
5. **Update the truth tables**: flip rows in `docs/QNX_EVIDENCE.md` from *Drafted* to *Verified* only with committed QNX logs; edit the
   status table at the top of `README.md`; add the report to `JUDGES.md`.
6. **Video** (under 3 min, no music, no logos; script in the original `prompt.md` section 8) using the dashboard on the QNX guest
   (`python3 host/bulkhead-dashboard/server.py --guest <ip> --faults host/bulkhead-gauntlet/faults.json`). Say plainly that timings are virtualised.
7. **Codelab**: run `docs/CODELAB.md` once on your SDP, fix it, publish it (GitHub Pages or the repo) and put the URL in the Devpost bonus field.
8. **Devpost**: category Automotive & Mobility; repo URL; video URL; text from `README.md`; name SDP 8.0.x, QEMU version, `qcc -V` output from `build-qnx.toolchain.txt`.
9. Final check from a fresh clone: `make test` passes; `grep -rn "pending" README.md JUDGES.md docs/` shows nothing you forgot to fill.
