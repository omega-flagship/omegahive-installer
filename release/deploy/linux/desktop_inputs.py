#!/usr/bin/env python3
"""Gather the prebuilt files the Mac and Windows zips carry, each with its .sha256.

The installer of the pinned hive looks for these files in install/macos/ and
stops, or quietly skips a part, when one is missing. The names come from that
hive's own Install OmegaHive.command, pins.sh, and core-dependency.json, so a
file the installer would not find stops the build here.

  desktop_inputs.py key --hive DIR
      print the runtime release tag for the hive's SWI-Prolog and janus pins
  desktop_inputs.py carried --dest DIR
      take Code and Tools from the release desktop-carried.json names (needs gh)
  desktop_inputs.py gather --hive DIR --runtime DIR --carried DIR --create ZIP --out DIR
      write the Omega core bundle, check every file, and write mac.list and win.list

Appends to GITHUB_OUTPUT when that variable is set.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CARRIED = HERE / 'desktop-carried.json'
COMMAND = 'install/macos/Install OmegaHive.command'
RUNTIME_INPUTS = ('install/macos/build-swipl-bundle.sh', 'install/macos/build-swipl-bundle-linux.sh')
RUNTIME_LOCKS = re.compile(r'\Abundle-(tools|py|deps)-(osx-arm64|linux-64)\.txt\Z')
RUNTIME_PINS = re.compile(r'\A(MICROMAMBA_|SWIPL_|JANUS_SWI_)')
ASSIGN = re.compile(r'\A([A-Z][A-Z0-9_]*)=(.*)\Z')


def argument(flag, required=True):
    args = sys.argv[2:]
    if flag not in args:
        if required:
            raise SystemExit(f'missing {flag}')
        return None
    return args[args.index(flag) + 1]


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def write_checksum(path):
    path = Path(path)
    Path(str(path) + '.sha256').write_text(f'{sha256_file(path)}  {path.name}\n')


def check_file(path):
    """The file, beside a .sha256 that names it and matches its bytes."""
    path = Path(path)
    sidecar = Path(str(path) + '.sha256')
    if not path.is_file():
        raise SystemExit(f'missing {path.name}')
    if not sidecar.is_file():
        raise SystemExit(f'missing {sidecar.name}')
    fields = sidecar.read_text().split()
    if len(fields) != 2 or fields[1].lstrip('*') != path.name:
        raise SystemExit(f'{sidecar.name} does not name {path.name}')
    if fields[0].lower() != sha256_file(path):
        raise SystemExit(f'{path.name} does not match {sidecar.name}')
    return path


def read_pins(hive):
    """The plain NAME=value lines of the hive's pins.sh."""
    pins = {}
    for line in (Path(hive) / 'install/macos/pins.sh').read_text().splitlines():
        match = ASSIGN.match(line.strip())
        if match:
            pins[match.group(1)] = match.group(2).strip('"\'')
    return pins


def swipl_version(pins):
    tag = pins.get('SWIPL_TAG', '')
    if re.fullmatch(r'V[0-9]+\.[0-9]+\.[0-9]+', tag) is None:
        raise SystemExit(f'pins.sh SWIPL_TAG is {tag!r}, not V<major>.<minor>.<patch>')
    return tag[1:]


def runtime_key(hive):
    """One tag per set of runtime build inputs: the two build scripts, their locks, and their pins."""
    hive = Path(hive)
    pins = read_pins(hive)
    digest = hashlib.sha256()
    names = list(RUNTIME_INPUTS)
    names += sorted('install/macos/locks/' + p.name for p in (hive / 'install/macos/locks').iterdir()
                    if RUNTIME_LOCKS.match(p.name))
    if len(names) != len(RUNTIME_INPUTS) + 6:
        raise SystemExit('the hive does not have the six SWI-Prolog bundle locks')
    for name in names:
        digest.update(name.encode() + b'\0' + (hive / name).read_bytes() + b'\0')
    for name in sorted(pins):
        if RUNTIME_PINS.match(name):
            digest.update(f'{name}={pins[name]}\n'.encode())
    return f'runtime-swipl-{swipl_version(pins)}-{digest.hexdigest()[:12]}'


def installer_names(hive):
    """What the pinned installer looks for beside itself, read from the installer."""
    hive = Path(hive)
    text = (hive / COMMAND).read_text()
    pins = read_pins(hive)
    janus = pins.get('JANUS_SWI_VERSION')
    if not janus:
        raise SystemExit('pins.sh has no JANUS_SWI_VERSION')

    def one(pattern):
        found = re.findall(pattern, text)
        if len(found) != 1:
            raise SystemExit(f'{COMMAND} does not name one file for {pattern}')
        return found[0].replace('$JANUS_VERSION', janus)

    names = {
        'mac_swipl': one(r'SWI_BUNDLE=\$SCRIPT_DIR/(swipl-[0-9.]+-macos-arm64\.tar\.gz)'),
        'mac_janus': one(r'JANUS_WHEEL=\$SCRIPT_DIR/(janus_swi-\$JANUS_VERSION-[A-Za-z0-9_.-]+macosx[A-Za-z0-9_.-]+\.whl)'),
        'linux_swipl': one(r'SWI_BUNDLE=\$SCRIPT_DIR/(swipl-[0-9.]+-linux-x86_64\.tar\.gz)'),
        'linux_janus': one(r'JANUS_WHEEL=\$SCRIPT_DIR/(janus_swi-\$JANUS_VERSION-[A-Za-z0-9_.-]+linux_x86_64\.whl)'),
        'code': one(r'CODE_TARBALL=\$SCRIPT_DIR/(omegacode-[0-9a-f]+\.tgz)'),
    }
    commit = pins.get('OMEGA_TOOLS_COMMIT', '')
    if re.fullmatch(r'[0-9a-f]{40}', commit) is None:
        raise SystemExit('pins.sh has no OMEGA_TOOLS_COMMIT')
    names['tools'] = f'omega-tools-{commit[:7]}.tgz'
    version = swipl_version(pins)
    for key in ('mac_swipl', 'linux_swipl'):
        if not names[key].startswith(f'swipl-{version}-'):
            raise SystemExit(f'{COMMAND} names {names[key]}, but pins.sh pins SWI-Prolog {version}')
    revision = json.loads((hive / 'core-dependency.json').read_text())['revision']
    if re.fullmatch(r'[0-9a-f]{40}', revision) is None:
        raise SystemExit('core-dependency.json has no revision')
    names['core'] = f'omega-core-{revision[:7]}.bundle'
    return names


def output(**values):
    lines = ''.join(f'{key}={value}\n' for key, value in values.items())
    sys.stdout.write(lines)
    target = os.environ.get('GITHUB_OUTPUT')
    if target:
        with open(target, 'a') as handle:
            handle.write(lines)


def carried(dest):
    """Code and Tools as the v0.43 Mac zip carried them, each checked against its pinned sha256."""
    spec = json.loads(CARRIED.read_text())
    if spec.get('schema') != 'omegahive-desktop-carried/1':
        raise SystemExit('desktop-carried.json has another schema')
    source = spec['source']
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as work:
        subprocess.run(['gh', 'release', 'download', source['release'], '-R', source['repository'],
                        '-p', source['asset'], '-D', work], check=True)
        archive = Path(work) / source['asset']
        if sha256_file(archive) != source['sha256']:
            raise SystemExit(f"{source['asset']} does not match its pinned sha256")
        with zipfile.ZipFile(archive) as bundle:
            for row in spec['files']:
                body = bundle.read(source['member_dir'] + row['name'])
                if hashlib.sha256(body).hexdigest() != row['sha256']:
                    raise SystemExit(f"{row['name']} in {source['asset']} does not match its pinned sha256")
                (dest / row['name']).write_bytes(body)
                write_checksum(dest / row['name'])
                print(row['name'], row['sha256'])


def gather(hive, runtime, carried_dir, create, out):
    hive, runtime, carried_dir, create, out = map(Path, (hive, runtime, carried_dir, create, out))
    names = installer_names(hive)
    out.mkdir(parents=True, exist_ok=True)
    core = out / names['core']
    subprocess.run([sys.executable, '-I', 'scripts/setup_core.py', '--bundle', str(core)], cwd=hive, check=True,
                   stdout=subprocess.DEVNULL)
    write_checksum(core)
    if re.fullmatch(r'omegadesign-[0-9A-Za-z.+-]+\.zip', create.name) is None:
        raise SystemExit(f'the Create zip is named {create.name}, not omegadesign-<version>.zip')
    common = [core, check_file(create), check_file(carried_dir / names['code']), check_file(carried_dir / names['tools'])]
    mac = common + [check_file(runtime / names['mac_swipl']), check_file(runtime / names['mac_janus'])]
    win = common + [check_file(runtime / names['linux_swipl']), check_file(runtime / names['linux_janus'])]
    for path in common:
        check_file(path)
    (out / 'mac.list').write_text(''.join(f'{p}\n' for p in mac))
    (out / 'win.list').write_text(''.join(f'{p}\n' for p in win))
    for path in mac + win[len(common):]:
        print(path.name, sha256_file(path))


def main():
    command = sys.argv[1] if len(sys.argv) > 1 else ''
    if command == 'key':
        output(runtime_tag=runtime_key(argument('--hive')))
    elif command == 'carried':
        carried(argument('--dest'))
    elif command == 'gather':
        gather(argument('--hive'), argument('--runtime'), argument('--carried'), argument('--create'),
               argument('--out'))
    else:
        raise SystemExit(__doc__)


if __name__ == '__main__':
    main()
