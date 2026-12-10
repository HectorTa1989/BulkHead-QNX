#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Render snippets, build and boot the QEMU guest. UNTESTED on a real SDP (spike V1). Needs: source qnxsdp-env.sh.
# usage: scripts/make-image.sh [--secpol-policy secpol/merged.txt] [--dir ~/bulkhead-image]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IMG="$HOME/bulkhead-image"; POLICY=""
while [ $# -gt 0 ]; do case "$1" in --secpol-policy) POLICY="$2"; shift 2;; --dir) IMG="$2"; shift 2;; *) echo "unknown $1" >&2; exit 2;; esac; done
command -v mkqnximage >/dev/null || { echo "mkqnximage not found: source ~/qnx800/qnxsdp-env.sh" >&2; exit 1; }
[ -x "$ROOT/build/qnx/supervisor" ] || { echo "build first: scripts/build-qnx.sh" >&2; exit 1; }
KEY="${SSH_IDENT:-$HOME/.ssh/qnx.pub}"; [ -f "$KEY" ] || { echo "ssh public key $KEY missing (ssh-keygen -f ~/.ssh/qnx)" >&2; exit 1; }
mkdir -p "$IMG/local/snippets"; cd "$IMG"
LAUNCH=""; [ -n "$POLICY" ] && LAUNCH="on -T supervisor_t"
for f in "$ROOT"/image/local/snippets/*.in; do
  out="$IMG/local/snippets/$(basename "${f%.in}")"
  sed -e "s|@BH_BUILD@|$ROOT/build/qnx|g" -e "s|@SUPERVISOR_LAUNCH@|$LAUNCH|g" "$f" > "$out"
done
OPTS=(--type=qemu --arch=x86_64 --hostname=bulkhead "--ssh-ident=$KEY" --data-size=4000 --data-inodes=80000 --ram=2G --cpu=4)
[ -n "$POLICY" ] && OPTS+=(--secpol=secure "--policy=$ROOT/$POLICY")
mkqnximage "${OPTS[@]}" --run=-h
sleep 40
echo "guest IP: $(mkqnximage --getip)"
