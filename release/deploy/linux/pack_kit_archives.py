#!/usr/bin/env python3
"""Write the kit archives next to the manifest. They are pipeline artifacts, not git files.

source.tar.gz is packed from the deploy pin's hive commit in the omegahive checkout
named by --hive, and the UI tar from --ui-dist, which must be the pinned omegahive-ui
image's /app/dist. install.py, bootstrap.py, and installer.sh are copied beside them.
omegadesign.zip is packed from --design-src and omega-tools.zip from --tools-src, the
omega-tools commit the deploy pin names or the one tools-pin.json holds (--tools-commit).
"""
import gzip
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from deploy_choice import TAG, UI_IMAGE, runtime_pin


def release_id_for(deploy):
    """A Linux release identity unique to this deploy tag.

    recover_partial refuses a different release_id, so a shared template id would let
    one deploy's installer clear another deploy's incomplete install.
    """
    tag = deploy.get('tag')
    if not isinstance(tag, str) or TAG.fullmatch(tag) is None:
        raise SystemExit(f'the deploy pin has no pr-<n> tag: {tag!r}')
    return f'hive-{tag}'

HERE = Path(__file__).resolve().parent
INPUTS = HERE / 'kit-inputs'
PREFIX = 'omegahive'
SKIP_APP = {'__pycache__', '.git', 'node_modules', '.venv', 'venv', 'data', 'store', 'var'}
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


def download(url):
    try:
        with urllib.request.urlopen(url, timeout=120) as response:
            return response.read()
    except OSError as error:
        raise SystemExit(f'could not download {url}: {error}') from error


def lock_janus(path):
    for line in Path(path).read_text().splitlines():
        if line.startswith('janus-swi=='):
            return line.split('==', 1)[1].split()[0]
    raise SystemExit(f'{path} does not pin janus-swi')


def apply_runtime(release, pins, janus_locked):
    """Point SWI-Prolog, PeTTa and janus-swi at the tag. Keep the 3.12 standalone build."""
    runtime = runtime_pin(pins)
    version = release.get('python_version')
    if not isinstance(version, str) or not version.startswith(runtime['python'] + '.'):
        raise SystemExit(f"the kit Python is {version}, the pin asks for {runtime['python']}")
    if runtime['janus_swi'] != janus_locked:
        raise SystemExit(
            f"runtime.janus_swi is {runtime['janus_swi']}, the lock installs {janus_locked}")
    release['swipl_version'] = runtime['swipl']
    release['petta_commit'] = runtime['petta']
    for platform in release['platforms'].values():
        swipl = platform['swipl_source']
        if swipl['sha256'] != runtime['swipl_sha256']:
            url = f"https://www.swi-prolog.org/download/devel/src/swipl-{runtime['swipl']}.tar.gz"
            body = download(url)
            if sha256(body) != runtime['swipl_sha256']:
                raise SystemExit('the SWI-Prolog tarball does not match runtime.swipl_sha256')
            swipl['url'] = url
            swipl['sha256'] = runtime['swipl_sha256']
            swipl['bytes'] = len(body)
        petta = platform['petta_source']
        if runtime['petta'] not in petta['url']:
            url = f"https://github.com/trueagi-io/PeTTa/archive/{runtime['petta']}.tar.gz"
            body = download(url)
            petta['url'] = url
            petta['bytes'] = len(body)
            petta['sha256'] = sha256(body)
    return runtime


def source_digest(folder):
    digest = hashlib.sha256()
    files = [folder / 'plugin.json']
    files.extend(sorted(
        path for path in folder.rglob('*')
        if path.is_file() and path.suffix in ('.py', '.metta')
        and not (set(path.relative_to(folder).parts[:-1]) & SKIP_APP)))
    lock = folder / 'ui' / 'bundle.lock.json'
    if lock.is_file():
        files.append(lock)
    for path in files:
        if path.is_symlink():
            raise SystemExit(f'Create contains a symlink: {path}')
        digest.update(str(path.relative_to(folder)).encode() + b'\0' + path.read_bytes() + b'\0')
    return 'sha256:' + digest.hexdigest()


def pack_app(folder, dest, app_id, lock):
    """Zip one app folder the way both installers unpack it: <app_id>-release/<version>/ and every file but the
    SKIP_APP ones, with the hive's source digest and the sha256 of the one file its pin binds (lock, relative)."""
    folder = Path(folder)
    manifest = json.loads((folder / 'plugin.json').read_text())
    if manifest.get('id') not in (None, app_id):
        raise SystemExit(f"{folder} holds the app {manifest.get('id')!r}, not {app_id}")
    version = manifest.get('version')
    if not isinstance(version, str) or not version:
        raise SystemExit(f'{app_id} plugin.json has no version')
    lock = folder / lock
    if not lock.is_file():
        raise SystemExit(f'{app_id} has no {lock.relative_to(folder)}')
    prefix = f'{app_id}-release/{version}/'
    files = []
    for path in sorted(p for p in folder.rglob('*') if p.is_file()):
        if set(path.relative_to(folder).parts) & SKIP_APP:
            continue
        if path.is_symlink():
            raise SystemExit(f'{app_id} contains a symlink: {path}')
        rel = path.relative_to(folder).as_posix()
        body = path.read_bytes()
        mode = '100755' if path.stat().st_mode & 0o111 else '100644'
        files.append((rel, mode, body))
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, 'w') as archive:
        dirs = set()
        for rel, _, _ in files:
            acc = prefix[:-1]
            for part in PurePosixPath(rel).parts[:-1]:
                acc += '/' + part
                dirs.add(acc)
        for name in sorted(dirs):
            info = zipfile.ZipInfo(name + '/')
            info.external_attr = (stat.S_IFDIR | 0o755) << 16
            info.CRC = 0
            info.file_size = info.compress_size = 0
            archive.writestr(info, b'')
        for rel, mode, body in files:
            info = zipfile.ZipInfo(prefix + rel)
            info.external_attr = (0o755 if mode == '100755' else 0o644) << 16
            archive.writestr(info, body)
    dest = Path(dest)
    dest.write_bytes(raw.getvalue())
    rows = [{'path': rel, 'bytes': len(body), 'sha256': sha256(body), 'mode': mode}
            for rel, mode, body in files]
    return {
        'version': version,
        'digest': source_digest(folder),
        'lock_sha256': sha256(lock.read_bytes()),
        'bytes': dest.stat().st_size,
        'sha256': sha256(dest.read_bytes()),
        'prefix': prefix,
        'files': rows,
    }


def pack_create(folder, dest):
    """Zip omegadesign-app the way both installers unpack it."""
    return pack_app(folder, dest, 'omegadesign', 'ui/bundle.lock.json')


TOOLS_PIN = HERE / 'tools-pin.json'


def tools_choice(deploy, tools_commit, pin_path=TOOLS_PIN):
    """Which omega-tools the kit carries: the deploy pin's own commit, unless tools-pin.json holds it at another,
    reviewed one (omegahive's install/staging-exceptions.json records the same hold for the Mac and Windows zips).
    tools_commit is the commit of the source folder given; a held pin also names the digest and lock the packed folder
    must give, so the kit never carries a Tools release no installer was checked with."""
    staging = deploy['repos']['omega-tools']['commit']
    spec = json.loads(Path(pin_path).read_text())
    if spec.get('schema') != 'omegahive-linux-tools-pin/1':
        raise SystemExit('tools-pin.json has another schema')
    held = spec.get('held')
    if held is None:
        if tools_commit != staging:
            raise SystemExit(f'the Tools source is {tools_commit}, the deploy pin is {staging}')
        return {'commit': staging, 'held': False}
    if held.get('staging') != staging:
        raise SystemExit(f"tools-pin.json holds Tools against staging {held.get('staging')}, the deploy pin is now "
                         f'{staging}: review the hold (remove it if staging carries the fix)')
    if tools_commit != held['commit']:
        raise SystemExit(f"the Tools source is {tools_commit}, tools-pin.json holds {held['commit']}")
    return {'commit': held['commit'], 'held': True, 'digest': held['digest'], 'lock_sha256': held['lock_sha256'],
            'version': held['version']}


def tools_plan(deploy, pin_path=TOOLS_PIN):
    """Where the workflow takes the Tools source from: the held tarball the desktop zips carry (desktop_inputs.py
    carried), or a checkout of omega-tools at the deploy pin's commit."""
    staging = deploy['repos']['omega-tools']['commit']
    held = json.loads(Path(pin_path).read_text()).get('held')
    if held is None:
        return {'held': '0', 'commit': staging, 'carried': ''}
    carried = json.loads((HERE / 'desktop-carried.json').read_text())
    if held['carried'] not in {row['name'] for row in carried['files']}:
        raise SystemExit(f"desktop-carried.json does not carry {held['carried']}, the Tools release tools-pin.json holds")
    tools_choice(deploy, held['commit'], pin_path)
    return {'held': '1', 'commit': held['commit'], 'carried': held['carried']}


def set_app(release, app_id, path, packed):
    """Put the packed app into the release manifest, replacing its entry or adding one."""
    entry = {'id': app_id, 'path': path, 'bytes': packed['bytes'], 'sha256': packed['sha256'],
             'digest': packed['digest'], 'prefix': packed['prefix'], 'files': packed['files']}
    for app in release['apps']:
        if app['id'] == app_id:
            app.update(entry)
            return
    release['apps'].append(entry)


def retarget(hive, pins_path, ui_dist, ui_source, design_src=None, create_stamp=None, tools_src=None,
             tools_commit=None):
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
    apply_runtime(release, deploy, lock_janus(INPUTS / 'core.lock'))
    release['apps'] = [app for app in release['apps'] if app['id'] != 'omegaassist']
    if design_src is not None:
        packed = pack_create(design_src, INPUTS / 'omegadesign.zip')
        if create_stamp is not None:
            Path(create_stamp).write_text(json.dumps({
                key: packed[key] for key in ('version', 'digest', 'lock_sha256', 'sha256')}) + '\n')
        design_pin = {'path': 'omegadesign.zip', 'bytes': packed['bytes'], 'sha256': packed['sha256']}
        replaced = False
        for app in release['apps']:
            if app['id'] == 'omegadesign':
                app['bytes'] = packed['bytes']
                app['sha256'] = packed['sha256']
                app['digest'] = packed['digest']
                app['prefix'] = packed['prefix']
                app['files'] = packed['files']
                app['path'] = 'omegadesign.zip'
                replaced = True
        if not replaced:
            raise SystemExit('the kit has no omegadesign app to retarget')
    if tools_src is not None:
        choice = tools_choice(deploy, tools_commit)
        packed = pack_app(tools_src, INPUTS / 'omega-tools.zip', 'omega-tools', 'release-data.lock.json')
        if choice['held'] and (packed['digest'], packed['lock_sha256'], packed['version']) != (
                choice['digest'], choice['lock_sha256'], choice['version']):
            raise SystemExit('the held Tools source does not give the digest, lock and version tools-pin.json records')
        set_app(release, 'omega-tools', 'omega-tools.zip', packed)
        tools_pin = {'path': 'omega-tools.zip', 'bytes': packed['bytes'], 'sha256': packed['sha256']}
    if sorted(app['id'] for app in release['apps']) != ['omega-tools', 'omegadesign']:
        raise SystemExit('the kit must carry Create and the Tools app and no other app: pass --tools-src')
    release['release_id'] = release_id_for(deploy)
    # Copy the helpers before serializing the release: the release names the helper by
    # bytes and sha256, and build_kit refuses a pin that disagrees with the outer artifact.
    copies = {
        'install.py': write_file('install.py', (HERE / 'install.py').read_bytes()),
        'installer.sh': write_file('installer.sh', (HERE / 'installer.sh').read_bytes()),
        'bootstrap.py': write_file('bootstrap.py', (HERE / 'bootstrap.py').read_bytes()),
    }
    release['bootstrap']['helper'] = {
        'path': copies['bootstrap.py']['path'],
        'bytes': copies['bootstrap.py']['bytes'],
        'sha256': copies['bootstrap.py']['sha256'],
    }
    release_body = (json.dumps(release, indent=1, sort_keys=True) + '\n').encode()
    release_pin = write_file('release-manifest.json', release_body)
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
    by_name['bootstrap.py'] = copies['bootstrap.py']
    by_name['ui-dist-r2.tar.gz'] = release['ui_prebuilt']['archive']
    by_name['ui-dist-r2.manifest.json'] = release['ui_prebuilt']['manifest']
    if design_src is not None:
        by_name['omegadesign.zip'] = design_pin
    order = [row['path'] for row in spec['artifacts'] if row['path'] != 'omegaassist.zip']
    if tools_src is not None:
        by_name['omega-tools.zip'] = tools_pin
        if 'omega-tools.zip' not in order:
            order.insert(order.index('omegadesign.zip') + 1, 'omega-tools.zip')
    spec['artifacts'] = [by_name[name] for name in order]
    spec['release_manifest'] = release_pin
    spec['installer_template'] = copies['installer.sh']
    body = (json.dumps(spec, indent=1, sort_keys=True) + '\n').encode()
    path = HERE / 'kit-inputs.json'
    path.write_bytes(body)
    os.chmod(path, 0o644)
    print(commit, tree)


def main():
    if '--tools-plan' in sys.argv:
        plan = tools_plan(json.loads(Path(argument('--tools-plan')).read_text()))
        lines = ''.join(f'{key}={value}\n' for key, value in plan.items())
        print(lines, end='')
        if os.environ.get('GITHUB_OUTPUT'):
            with open(os.environ['GITHUB_OUTPUT'], 'a') as handle:
                handle.write(lines)
        return
    hive = argument('--hive')
    deploy_pins = argument('--deploy-pins')
    ui_dist = argument('--ui-dist')
    ui_source = argument('--ui-source')
    design_src = argument('--design-src') if '--design-src' in sys.argv else None
    create_stamp = argument('--create-stamp') if '--create-stamp' in sys.argv else None
    tools_src = argument('--tools-src') if '--tools-src' in sys.argv else None
    tools_commit = argument('--tools-commit') if '--tools-commit' in sys.argv else None
    if tools_src is not None and (tools_commit is None or re.fullmatch('[a-f0-9]{40}', tools_commit) is None):
        raise SystemExit('--tools-src needs --tools-commit, the 40-hex commit the folder holds')
    if hive is None or deploy_pins is None:
        raise SystemExit('pack_kit_archives.py needs --hive and --deploy-pins')
    retarget(Path(hive), deploy_pins, ui_dist, ui_source, design_src, create_stamp, tools_src, tools_commit)
    print('retargeted')


if __name__ == '__main__':
    main()
