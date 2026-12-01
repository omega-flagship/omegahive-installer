#!/usr/bin/env python3
"""Write the kit archives next to the manifest. They are pipeline artifacts, not git files.

The zip and UI tar are copied from ci/linux-x86/inputs. source.tar.gz is packed from the
omegahive checkout named by --hive, at the commit in kit-inputs.json. The bytes must match
the pins in that manifest.
"""
import gzip
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
INPUTS = HERE / 'kit-inputs'
PUBLIC = REPO / 'ci' / 'linux-x86' / 'inputs'
PREFIX = 'omegahive'
COPIES = ('omegaassist.zip', 'omegadesign.zip', 'ui-dist-r2.tar.gz')
LINUX_FILES = ('install.py', 'control.py', 'serve.py', 'omegahive.service.in')


def sha256(body):
    return hashlib.sha256(body).hexdigest()


def pack_source(hive, commit):
    listing = subprocess.check_output(['git', '-C', str(hive), 'ls-tree', '-r', commit], text=True)
    files = []
    for line in listing.splitlines():
        meta, path = line.split('\t', 1)
        mode, kind, blob = meta.split()
        if kind != 'blob':
            continue
        body = subprocess.check_output(['git', '-C', str(hive), 'cat-file', 'blob', blob])
        files.append((path, '100755' if mode == '100755' else '100644', body))
    for name in LINUX_FILES:
        files.append((f'deploy/linux/{name}', '100644', (HERE / name).read_bytes()))
    dirs = {PREFIX}
    for path, _, _ in files:
        acc = PREFIX
        for part in PurePosixPath(path).parts[:-1]:
            acc += '/' + part
            dirs.add(acc)
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode='w', format=tarfile.GNU_FORMAT) as archive:
        for name in sorted(dirs):
            info = tarfile.TarInfo(name + '/')
            info.type = tarfile.DIRTYPE
            info.mode = 0o755
            info.size = 0
            info.mtime = 0
            info.uid = info.gid = 0
            archive.addfile(info)
        for path, mode, body in files:
            info = tarfile.TarInfo(f'{PREFIX}/{path}')
            info.size = len(body)
            info.mode = 0o755 if mode == '100755' else 0o644
            info.mtime = 0
            info.uid = info.gid = 0
            archive.addfile(info, io.BytesIO(body))
    return gzip.compress(raw.getvalue(), mtime=0)


def main():
    hive = None
    args = sys.argv[1:]
    if '--hive' in args:
        hive = Path(args[args.index('--hive') + 1])
    spec = json.loads((HERE / 'kit-inputs.json').read_text())
    pins = {row['path']: row for row in spec['artifacts']}
    INPUTS.mkdir(mode=0o755, exist_ok=True)
    written = []
    if hive is not None:
        body = pack_source(hive, spec['github']['commit'])
        row = pins['source.tar.gz']
        if len(body) != row['bytes'] or sha256(body) != row['sha256']:
            raise SystemExit(f"source.tar.gz is {len(body)} {sha256(body)}, pin is {row['bytes']} {row['sha256']}")
        (INPUTS / 'source.tar.gz').write_bytes(body)
        os.chmod(INPUTS / 'source.tar.gz', 0o644)
        written.append('source.tar.gz')
    for name in COPIES:
        src = PUBLIC / name
        body = src.read_bytes()
        row = pins[name]
        if len(body) != row['bytes'] or sha256(body) != row['sha256']:
            raise SystemExit(f"{name} does not match kit-inputs.json")
        dest = INPUTS / name
        shutil.copyfile(src, dest)
        os.chmod(dest, 0o644)
        written.append(name)
    print(' '.join(written))


if __name__ == '__main__':
    main()
