# Building the Bulkhead image (your own SDP; no QNX files are committed here)

Host: Ubuntu 22.04/24.04 x86_64 with KVM, QEMU 8+, SDP 8.0 installed through QNX Software Center, user in the `kvm`
and `libvirt` groups. Then:

```
source ~/qnx800/qnxsdp-env.sh
scripts/build-qnx.sh            # make PLATFORM=qnx: needs qcc (UNTESTED: spike V2)
scripts/make-image.sh           # renders the snippets, runs mkqnximage, boots the guest, prints its IP
scripts/run-gauntlet.sh         # dashboard + gauntlet + report against that IP
```

`local/snippets/*.in` are templates. `make-image.sh` fills in the build directory and copies the result into the
image directory's `local/snippets/`. Snippet line format is the mkifs buildfile format (the mkqnximage page says
exactly that); the attribute syntax used here is the common one and is **unverified** until spike V1/V2 passes.

The default image is deliberately open (root shell, sshd with root login, default accounts). This is a lab rig:
never expose it beyond the libvirt bridge.
