#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Day-0 spikes V1..V8 against a booted Bulkhead image. UNTESTED: this is the checklist as commands.
# usage: scripts/spikes/spikes.sh <v1|v2|v3|v4|v5|v6|v7|v8|all> [guest-ip]
# Output goes to evidence/ (real QNX output only). Paste the findings into docs/SPIKES.md.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
IP="${2:-$(mkqnximage --getip 2>/dev/null)}"
KEY="${SSH_KEY:-$HOME/.ssh/qnx}"
SSH=(ssh -i "$KEY" -o StrictHostKeyChecking=no -o ConnectTimeout=10 "root@$IP")
SCP=(scp -i "$KEY" -o StrictHostKeyChecking=no)
OUT="$ROOT/evidence/spikes"; mkdir -p "$OUT" "$ROOT/evidence/boot" "$ROOT/evidence/secpol" "$ROOT/build/spikes"
QCC=(qcc -Vgcc_ntox86_64 -lang-c++)

v1() { { echo "# V1 $(date -u +%FT%TZ) guest $IP"; "${SSH[@]}" 'uname -a; echo; pidin info; echo; pidin ar | head -40'; } | tee "$ROOT/evidence/boot/v1-boot.txt"; }
v2() {
  cat > build/spikes/hello.cpp <<'CPP'
#include <cstdio>
#include <string>
int main() { std::string s = "hello from QNX C++17"; std::printf("%s\n", s.c_str()); return 0; }
CPP
  "${QCC[@]}" -o build/spikes/hello build/spikes/hello.cpp && "${SCP[@]}" build/spikes/hello "root@$IP:/tmp/hello" && "${SSH[@]}" /tmp/hello | tee "$OUT/v2-hello.txt"
  qcc -V 2>&1 | head -8 | tee "$OUT/v2-toolchain.txt"
}
probe() { "${QCC[@]}" -o build/spikes/probe_rt scripts/spikes/probe_rt.cpp && "${SCP[@]}" build/spikes/probe_rt "root@$IP:/tmp/probe_rt"; }
v3() { probe && "${SSH[@]}" '/tmp/probe_rt v3' | tee "$OUT/v3-priority.txt"; "${SSH[@]}" 'on -u 100:100 /tmp/probe_rt v3' 2>&1 | tee -a "$OUT/v3-priority.txt"; }
v4() { probe && "${SSH[@]}" '/tmp/probe_rt v4' | tee "$OUT/v4-sporadic.txt"; }
v5() { probe && "${SSH[@]}" '/tmp/probe_rt v5' | tee "$OUT/v5-runmask-timeout.txt"; }
v8() { probe && for p in 5000 2000; do "${SSH[@]}" "/tmp/probe_rt v8 $p"; done | tee "$OUT/v8-jitter.txt"; }
v6() {
  "${QCC[@]}" -I. -o build/spikes/probe_secpol scripts/spikes/probe_secpol.cpp guest/platform/plat_qnx.cpp -lsocket && "${SCP[@]}" build/spikes/probe_secpol "root@$IP:/tmp/probe_secpol" || return 1
  {
    echo "# V6 $(date -u +%FT%TZ): types must exist in the pushed policy (see secpol/README.md)"
    "${SSH[@]}" 'on -T simhw_t /tmp/probe_secpol server /dev/sim/probe & sleep 1
      echo "--- client with a rule (brakectl_t -> simhw_t): expect ALLOWED"; on -T brakectl_t /tmp/probe_secpol client /dev/sim/probe
      echo "--- client WITHOUT a rule (infotainment_t): expect DENIED"; on -T infotainment_t /tmp/probe_secpol client /dev/sim/probe
      echo "--- rogue attach to /dev/sim/brake (rogue_t has no allow_attach): expect DENIED"; on -T rogue_t /tmp/probe_secpol rogue /dev/sim/brake
      echo "--- how are denials surfaced?"; sloginfo 2>/dev/null | tail -20; slog2info 2>/dev/null | tail -20; which secpolmonitor
      pkill probe_secpol'
  } 2>&1 | tee "$ROOT/evidence/secpol/v6-denials.txt"
}
v7() { "${SSH[@]}" 'for t in plms plmsctrl slm slmctl server-monitor; do printf "%s: " $t; which $t || echo absent; done' | tee "$OUT/v7-supervisors.txt"; }

case "${1:-}" in
  v1|v2|v3|v4|v5|v6|v7|v8) "$1" ;;
  all) for s in v1 v2 v3 v4 v5 v6 v7 v8; do echo "=== $s"; $s; done ;;
  *) echo "usage: $0 v1|v2|v3|v4|v5|v6|v7|v8|all [guest-ip]" >&2; exit 2 ;;
esac
