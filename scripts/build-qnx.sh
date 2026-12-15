#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Cross-build the guest with your own QNX SDP. UNTESTED on a real SDP until spike V2 is done.
set -euo pipefail
cd "$(dirname "$0")/.."
if ! command -v qcc >/dev/null 2>&1; then
  echo "qcc not found. Run: source ~/qnx800/qnxsdp-env.sh   (QNX SDP 8.0 from QNX Software Center)" >&2
  exit 1
fi
qcc -V 2>&1 | head -5 | tee build-qnx.toolchain.txt || true
make PLATFORM=qnx all
ls -l build/qnx
echo "built build/qnx (record build-qnx.toolchain.txt in docs/SPIKES.md V2)"
