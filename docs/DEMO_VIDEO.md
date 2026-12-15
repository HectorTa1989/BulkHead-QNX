# QNX walkthrough recording

The [56.8-second narrated video](../submission/Bulkhead_QNX_walkthrough.mp4) is a live capture of the dashboard connected to a QNX Neutrino 8 guest in QEMU. It shows on-screen clicks selecting the monolith, injecting F05, seeing a collision, selecting Bulkhead, injecting the same fault, and seeing a safe stop. The narration uses the Windows Microsoft Zira female voice. Its timed script is in [narration.txt](../submission/narration.txt).

The source capture is `submission/2026-12-15 05-56-29.mp4`. `submission/make-narration.ps1` renders the voice clips and `submission/render.ps1` creates the final H.264/AAC MP4. The dashboard's green QNX platform banner remains visible. The final narration explicitly states that software emulation makes timing results unsuitable and that no QNX security policy was loaded.

The underlying guest messages are in [the raw telemetry log](../evidence/runs/20261215/dashboard/dashboard-20261214T224447Z.jsonl). See [QNX_EVIDENCE.md](QNX_EVIDENCE.md) for the narrow claims supported by this run.
