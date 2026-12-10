# Codelab (DRAFT): lock down a QNX 8.0 resource manager with security policy, in QEMU

About 2 hours. You will write a tiny resource manager, give it and a client their own security types, and watch an
unauthorised client and an unauthorised server get denied. **Draft status:** the policy syntax is taken from the QNX 8.0
documentation; the commands here have not yet been run end to end. Fix any step that differs on your SDP and note it.

Prerequisites: Ubuntu x86_64 with KVM, QEMU 8+, your own QNX SDP 8.0 (`source ~/qnx800/qnxsdp-env.sh`), an ssh key.

## 1. The server: `/dev/hello`

```cpp
// hello_rm.cpp: qcc -Vgcc_ntox86_64 -lang-c++ -o hello_rm hello_rm.cpp
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <sys/dispatch.h>
#include <sys/iofunc.h>

static resmgr_connect_funcs_t cf; static resmgr_io_funcs_t io; static iofunc_attr_t attr;
static int io_read(resmgr_context_t* ctp, io_read_t* msg, iofunc_ocb_t* ocb) {
    int s = iofunc_read_verify(ctp, msg, ocb, NULL); if (s != EOK) return s;
    static const char t[] = "hello\n"; int off = ocb->offset, left = (int)sizeof(t) - 1 - off;
    if (left > (int)msg->i.nbytes) left = (int)msg->i.nbytes;
    if (left <= 0) return _RESMGR_NPARTS(0);
    _IO_SET_READ_NBYTES(ctp, left); SETIOV(ctp->iov, t + off, left); ocb->offset += left; return _RESMGR_NPARTS(1);
}
int main() {
    dispatch_t* dpp = dispatch_create();
    iofunc_func_init(_RESMGR_CONNECT_NFUNCS, &cf, _RESMGR_IO_NFUNCS, &io); io.read = io_read;
    iofunc_attr_init(&attr, S_IFNAM | 0666, 0, 0);
    resmgr_attr_t ra; memset(&ra, 0, sizeof ra); ra.nparts_max = 1; ra.msg_max_size = 2048;
    if (resmgr_attach(dpp, &ra, "/dev/hello", _FTYPE_ANY, 0, &cf, &io, &attr) == -1) { perror("resmgr_attach"); return 1; }
    puts("attached /dev/hello");
    dispatch_context_t* ctp = dispatch_context_alloc(dpp);
    for (;;) { ctp = dispatch_block(ctp); dispatch_handler(ctp); }
}
```

The client is `cat /dev/hello`.

## 2. The policy (types and rules)

```
type hello_server_t;
type hello_client_t;
type intruder_t;
allow_attach hello_server_t /dev/hello;
allow hello_client_t hello_server_t : channel connect;
```

Nothing allows `intruder_t` to connect to `hello_server_t`, and nothing lets any other type attach `/dev/hello`.
A real image also needs rules for the system services: generate a base policy with `mkqnximage --secpol=open`, review it, and
merge (see `secpol/README.md` in this repo). Build a secure image with `--secpol=secure --policy=<merged file>`.

## 3. Run it

```
on -T hello_server_t ./hello_rm &
on -T hello_client_t cat /dev/hello       # expect: hello
on -T intruder_t cat /dev/hello           # expect: denied (open fails with a permission error)
on -T intruder_t ./hello_rm               # expect: resmgr_attach fails: this type has no allow_attach for /dev/hello
```

## 4. What to look at

How the denial surfaces (errno only, a log, a monitor tool) is exactly spike V6 in `docs/SPIKES.md`. Write down what you
observe; that is the useful result of this codelab. Bulkhead's F07 and F08 are the same two experiments inside a vehicle stack.
