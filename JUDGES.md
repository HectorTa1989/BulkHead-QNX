# For judges: a two-minute path

1. **Video** (under 3 min): `[pending: YouTube URL, added at submission]`.
2. **Containment report**: open `reference-linux/index.html` (self-contained, offline). Its banner says
   `LINUX REFERENCE RUN: NOT QNX`. A QNX report will appear at `evidence/runs/<date>/index.html` once the QNX run has
   been done; `[pending]`.
3. **QNX use, with file references and an honest state per row**: `docs/QNX_EVIDENCE.md`.
4. **What is verified and what is not**: top of `README.md` and `docs/SPIKES.md`.
5. **Run it**: `make test` (no dependencies beyond g++ and Python), then the commands in `README.md`.

If you only read one thing: the A/B result (Monolith crashes, Bulkhead holds) is produced by one set of service code
built two ways and judged by one verdict rule written down in `docs/PROTOCOL.md`. Every verdict is traceable to a
telemetry log under `runs/` next to the report.
