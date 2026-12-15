#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Run the whole gauntlet against the QNX guest and store the output as evidence. UNTESTED on a real guest.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IP="${1:-$(mkqnximage --getip)}"
D="$ROOT/evidence/runs/$(date -u +%Y%m%d)"; mkdir -p "$D"
cd "$ROOT/host/bulkhead-gauntlet"
python3 -m bulkhead_gauntlet --target qnx --guest "$IP" --baseline-secs 60 --seed 1 --out "$D" \
   --label "QNX 8.0 x86_64 in QEMU/KVM (virtualised timing)" --postmortems --report
echo "results: $D/results.json   report: $D/index.html"
