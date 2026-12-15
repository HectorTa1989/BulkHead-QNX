# For judges: a two-minute path

1. **Video** (57 seconds): `submission/Bulkhead_QNX_walkthrough.mp4`. Live QNX dashboard interaction, narrated by a female voice.
2. **Containment report**: open `reference-linux/index.html` (self-contained, offline). Its banner says
   `LINUX REFERENCE RUN: NOT QNX`. The narrower QNX F05 evidence is in `evidence/runs/20261215/dashboard/` and
   `docs/QNX_EVIDENCE.md`; a full QNX gauntlet report has not been produced.
3. **QNX use, with file references and an honest state per row**: `docs/QNX_EVIDENCE.md`.
4. **What is verified and what is not**: top of `README.md` and `docs/SPIKES.md`.
5. **Run it**: `make test` (no dependencies beyond g++ and Python), then the commands in `README.md`.

If you only read one thing: the A/B result (Monolith crashes, Bulkhead holds) is produced by one set of service code
built two ways and judged by one verdict rule written down in `docs/PROTOCOL.md`. Every verdict is traceable to a
telemetry log under `runs/` next to the report.
