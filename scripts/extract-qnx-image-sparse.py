#!/usr/bin/env python3
"""Extract the trusted QNX quickstart tar stream with a sparse raw disk.

Usage: cat qnx_sdp8.0_qemu_quickstart_*.tar.gz.* | python3 scripts/extract-qnx-image-sparse.py DEST
On NTFS, mark DEST/qemu/output/disk-qemu sparse with `fsutil sparse setflag` first.
"""
import os
import sys
import tarfile
from pathlib import Path

root = Path(sys.argv[1]).resolve()
root.mkdir(parents=True, exist_ok=True)
with tarfile.open(fileobj=sys.stdin.buffer, mode='r|gz') as archive:
    for member in archive:
        path = (root / member.name).resolve()
        if not path.is_relative_to(root):
            raise ValueError(f'unsafe archive path: {member.name}')
        if member.isdir():
            path.mkdir(parents=True, exist_ok=True)
            continue
        if not member.isfile():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        source = archive.extractfile(member)
        if source is None:
            continue
        if member.name == 'qemu/output/disk-qemu':
            print(f'sparse disk: {member.size:,} bytes', flush=True)
            with open(path, 'r+b') as target:
                target.truncate(0)
                target.truncate(member.size)
                offset = 0
                while offset < member.size:
                    block = source.read(min(1024 * 1024, member.size - offset))
                    if not block:
                        raise EOFError('truncated disk image')
                    if any(block):
                        target.seek(offset)
                        target.write(block)
                    offset += len(block)
                    if offset % (1024 * 1024 * 1024) == 0:
                        print(f'  {offset // (1024 * 1024 * 1024)} GiB read', flush=True)
        else:
            with open(path, 'wb') as target:
                while block := source.read(1024 * 1024):
                    target.write(block)
        try:
            os.chmod(path, member.mode)
        except OSError:
            pass
print('extraction complete', flush=True)
