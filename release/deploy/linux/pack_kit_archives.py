#!/usr/bin/env python3
"""Write the kit archives next to the manifest. They are pipeline artifacts, not git files.

Without --deploy-pins, the zip and UI tar are copied from ci/linux-x86/inputs and
source.tar.gz is packed from the omegahive checkout named by --hive. With --deploy-pins,
source.tar.gz is packed from that pin's hive commit and the UI tar is packed from
--ui-dist, which must be the pinned omegahive-ui image's /app/dist.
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

from deploy_choice import UI_IMAGE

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
    gz = bytearray(gzip.compress(raw.getvalue(), mtime=0))
    # CPython 3.10 writes OS byte 255 and 3.12 writes 3. The pin is the 3.12 byte.
    if len(gz) > 9:
        gz[9] = 3
    return bytes(gz)


def argument(flag):
    args = sys.argv[1:]
    if flag not in args:
        return None
    return args[args.index(flag) + 1]


def write_file(name, body):
    path = INPUTS / name
    path.write_bytes(body)
    os.chmod(path, 0o644)
    return {'path': name, 'bytes': len(body), 'sha256': sha256(body)}


def file_tree(files):
    sys.path.insert(0, str(HERE))
    import build_kit as kit
    entries = []
    for path, mode, body in files:
        blob = hashlib.sha1(b'blob ' + str(len(body)).encode() + b'\0' + body).hexdigest()
        entries.append((path, mode, blob))
    return kit.git_tree(entries)


def pack_ui(dist, commit, tree, built_with):
    if (not isinstance(commit, str) or len(commit) != 40 or any(c not in '0123456789abcdef' for c in commit)
            or not isinstance(tree, str) or len(tree) != 40 or any(c not in '0123456789abcdef' for c in tree)):
        raise SystemExit('the UI source commit and tree must be 40 hex digits')
    if not isinstance(built_with, str) or not 0 < len(built_with) <= 2048:
        raise SystemExit('the UI provenance line is missing')
    files = []
    root = Path(dist)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for name in dirnames + filenames:
            if (Path(dirpath) / name).is_symlink():
                raise SystemExit(f'the UI dist contains a symlink: {name}')
    for path in sorted(p for p in root.rglob('*') if p.is_file()):
        rel = path.relative_to(root).as_posix()
        if len('dist/' + rel) > 100:
            raise SystemExit(f'UI path is too long for a plain tar header: {rel}')
        body = path.read_bytes()
        if b'/Users/' in body:
            raise SystemExit(f'the built UI contains a macOS home path: {rel}')
        files.append((rel, body))
    dirs = {'dist'}
    for rel, _ in files:
        acc = 'dist'
        for part in PurePosixPath(rel).parts[:-1]:
            acc += '/' + part
            dirs.add(acc)
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode='w', format=tarfile.USTAR_FORMAT) as archive:
        for name in sorted(dirs):
            info = tarfile.TarInfo(name + '/')
            info.type = tarfile.DIRTYPE
            info.mode = 0o755
            info.size = 0
            info.mtime = 0
            info.uid = info.gid = 0
            archive.addfile(info)
        for rel, body in files:
            info = tarfile.TarInfo('dist/' + rel)
            info.size = len(body)
            info.mode = 0o644
            info.mtime = 0
            info.uid = info.gid = 0
            archive.addfile(info, io.BytesIO(body))
    gz = bytearray(gzip.compress(raw.getvalue(), mtime=0))
    if len(gz) > 9:
        gz[9] = 3
    manifest = {
        'built_with': built_with,
        'file_count': len(files),
        'files': {rel: {'bytes': len(body), 'sha256': sha256(body)} for rel, body in files},
        'format': 'omegahive.ui-prebuilt/1',
        'source_commit': commit,
        'source_tree': tree,
    }
    return bytes(gz), (json.dumps(manifest, indent=1, sort_keys=True) + '\n').encode()


def retarget(hive, pins_path, ui_dist, ui_source):
    """Point the workspace kit at the hive commit and the pinned UI image."""
    if ui_dist is None or ui_source is None:
        raise SystemExit('--deploy-pins needs --ui-dist and --ui-source')
    ui = json.loads(Path(ui_source).read_text())
    for key in ('commit', 'tree', 'built_with', 'image'):
        if key not in ui:
            raise SystemExit(f'the UI source file is missing {key}')
    if UI_IMAGE.fullmatch(ui['image']) is None or ui['image'] not in ui['built_with']:
        raise SystemExit('the UI provenance does not name the pinned image')
    deploy = json.loads(Path(pins_path).read_text())
    commit = deploy['repos']['omegahive']['commit']
    head = subprocess.check_output(['git', '-C', str(hive), 'rev-parse', 'HEAD'], text=True).strip()
    if head != commit:
        raise SystemExit(f'the hive checkout is {head}, the deploy pin is {commit}')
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
    tree = file_tree(files)
    source = pack_source(hive, commit)
    source_pin = write_file('source.tar.gz', source)
    rows = [{'path': path, 'bytes': len(body), 'sha256': sha256(body), 'mode': mode}
            for path, mode, body in files]
    release_path = INPUTS / 'release-manifest.json'
    release = json.loads(release_path.read_text())
    for platform in release['platforms'].values():
        payload = platform['source_payload']
        payload['bytes'] = source_pin['bytes']
        payload['sha256'] = source_pin['sha256']
        payload['files'] = rows
    release['source_revision'] = commit
    release['source_tree'] = tree
    by_path = {row['path']: row for row in rows}
    release['module_files'] = [by_path[row['path']] for row in release['module_files']]
    archive, manifest = pack_ui(ui_dist, ui['commit'], ui['tree'], ui['built_with'])
    archive_pin = write_file('ui-dist-r2.tar.gz', archive)
    manifest_pin = write_file('ui-dist-r2.manifest.json', manifest)
    parsed = json.loads(manifest)
    release['ui_prebuilt']['archive'] = archive_pin
    release['ui_prebuilt']['manifest'] = manifest_pin
    release['ui_prebuilt']['source_revision'] = parsed['source_commit']
    release['ui_prebuilt']['source_tree'] = parsed['source_tree']
    release_body = (json.dumps(release, indent=1, sort_keys=True) + '\n').encode()
    release_pin = write_file('release-manifest.json', release_body)
    copies = {
        'install.py': write_file('install.py', (HERE / 'install.py').read_bytes()),
        'installer.sh': write_file('installer.sh', (HERE / 'installer.sh').read_bytes()),
        'bootstrap.py': write_file('bootstrap.py', (HERE / 'bootstrap.py').read_bytes()),
    }
    spec = json.loads((HERE / 'kit-inputs.json').read_text())
    spec['github']['commit'] = commit
    spec['github']['tree'] = tree
    spec['github']['source_tarball_url'] = (
        'https://github.com/omega-flagship/omegahive/releases/download/deploy-'
        + deploy.get('tag', 'pin') + '/source-not-published.tar.gz')
    by_name = {row['path']: row for row in spec['artifacts']}
    by_name['source.tar.gz'] = source_pin
    by_name['release-manifest.json'] = release_pin
    by_name['install.py'] = copies['install.py']
    by_name['ui-dist-r2.tar.gz'] = release['ui_prebuilt']['archive']
    by_name['ui-dist-r2.manifest.json'] = release['ui_prebuilt']['manifest']
    spec['artifacts'] = [by_name[row['path']] for row in spec['artifacts']]
    spec['release_manifest'] = release_pin
    spec['installer_template'] = copies['installer.sh']
    body = (json.dumps(spec, indent=1, sort_keys=True) + '\n').encode()
    path = HERE / 'kit-inputs.json'
    path.write_bytes(body)
    os.chmod(path, 0o644)
    print(commit, tree)


def main():
    hive = argument('--hive')
    deploy_pins = argument('--deploy-pins')
    ui_dist = argument('--ui-dist')
    ui_source = argument('--ui-source')
    if hive is not None:
        hive = Path(hive)
    if deploy_pins is not None:
        if hive is None:
            raise SystemExit('--deploy-pins needs --hive')
        retarget(hive, deploy_pins, ui_dist, ui_source)
        print('retargeted')
        return
    spec = json.loads((HERE / 'kit-inputs.json').read_text())
    pins = {row['path']: row for row in spec['artifacts']}
    INPUTS.mkdir(mode=0o755, exist_ok=True)
    written = []
    if hive is not None:
        body = pack_source(hive, spec['github']['commit'])
        row = pins['source.tar.gz']
        if len(body) != row['bytes'] or sha256(body) != row['sha256']:
            raise SystemExit(f"source.tar.gz is {len(body)} {sha256(body)}, pin is {row['bytes']} {row['sha256']}")
        write_file('source.tar.gz', body)
        written.append('source.tar.gz')
    for name in COPIES:
        src = PUBLIC / name
        body = src.read_bytes()
        row = pins[name]
        if len(body) != row['bytes'] or sha256(body) != row['sha256']:
            raise SystemExit(f"{name} does not match kit-inputs.json")
        write_file(name, body)
        written.append(name)
    print(' '.join(written))


if __name__ == '__main__':
    main()
