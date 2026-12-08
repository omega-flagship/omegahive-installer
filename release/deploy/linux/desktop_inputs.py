#!/usr/bin/env python3
"""Gather the release-bound files of the one payload the three desktop releases carry.

The pinned hive's install/make-release.sh lists them in payload-manifest.json,
which its installer checks before any step. The versions are the hive's own
pins.sh and core-dependency.json; check-pins stops a build whose deploy pin
asks for another.

  desktop_inputs.py key --hive DIR
      print the runtime release tag for the hive's SWI-Prolog and janus pins
  desktop_inputs.py carried --dest DIR
      take Code and Tools from the release desktop-carried.json names (needs gh)
  desktop_inputs.py check-pins --hive DIR --deploy PINS_JSON --create CREATE_JSON
      stop when the deploy pin's runtime, Tools, or Create differs from the hive's pins.sh
  desktop_inputs.py payload --hive DIR --runtime DIR --carried DIR --create ZIP --out DIR
      write the core and Iter bundles and PeTTa, check every file, and write payload.list
  desktop_inputs.py same-payload --mac ZIP --windows ZIP --linux SCRIPT
      stop unless the three files carry the same payload

Appends to GITHUB_OUTPUT when that variable is set.
"""
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CARRIED = HERE / 'desktop-carried.json'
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


def deploy_mismatches(hive, deploy, create):
    """Where the deploy pin asks for another runtime, Tools or Create than the pinned hive's pins.sh, which is what
    the hive's installer checks every file against. Code has no commit to compare: the hive pins its release by digest
    (hive/core/code.py PUBLISHED_SERVICE_RELEASE) and setup-code.sh checks it."""
    pins = read_pins(hive)
    runtime = deploy.get('runtime', {})
    repos = deploy.get('repos', {})
    wanted = (
        ('SWI-Prolog', 'V' + str(runtime.get('swipl')), pins.get('SWIPL_TAG')),
        ('janus-swi', runtime.get('janus_swi'), pins.get('JANUS_SWI_VERSION')),
        ('PeTTa', runtime.get('petta'), pins.get('PETTA_COMMIT')),
        ('Tools', repos.get('omega-tools', {}).get('commit'), pins.get('OMEGA_TOOLS_COMMIT')),
        ('Create', create.get('version'), pins.get('OMEGADESIGN_VERSION')),
        ('Create digest', create.get('digest'), pins.get('OMEGADESIGN_DIGEST')),
        ('Create page lock', create.get('lock_sha256'), pins.get('OMEGADESIGN_LOCK_SHA256')),
    )
    return [f'{name}: the deploy pin has {deployed}, the hive commit pins {hived}'
            for name, deployed, hived in wanted if deployed != hived]


def petta(hive, out):
    """PeTTa at the hive's PETTA_COMMIT, as GitHub's codeload serves it, checked against PETTA_SHA256."""
    pins = read_pins(hive)
    commit = pins.get('PETTA_COMMIT', '')
    if re.fullmatch(r'[0-9a-f]{40}', commit) is None:
        raise SystemExit('pins.sh has no PETTA_COMMIT')
    path = Path(out) / f'petta-{commit[:7]}.tar.gz'
    with urllib.request.urlopen(f'https://codeload.github.com/trueagi-io/PeTTa/tar.gz/{commit}', timeout=300) as response:
        path.write_bytes(response.read())
    if sha256_file(path) != pins.get('PETTA_SHA256'):
        raise SystemExit(f'{path.name} does not match pins.sh PETTA_SHA256')
    return path, f'trueagi-io/PeTTa@{commit}'


def place(path, out, origin):
    """A copy of path in out with its .sha256 and .origin, which install/payload_manifest.py records."""
    path = Path(path)
    dest = Path(out) / path.name
    if path.resolve() != dest.resolve():
        dest.write_bytes(path.read_bytes())
    write_checksum(dest)
    Path(str(dest) + '.origin').write_text(origin + '\n')
    return dest


def payload(hive, runtime, carried_dir, create, out, fetch_petta=petta):
    """Every release-bound file of the one payload in out, each with its .sha256 and .origin, listed in payload.list
    for install/make-release.sh. The hive's payload_manifest.py checks each name against its pins when it writes
    payload-manifest.json; this checks the bytes of what comes from elsewhere first."""
    hive, runtime, carried_dir, create, out = map(Path, (hive, runtime, carried_dir, create, out))
    if not (hive / 'install/make-release.sh').is_file():
        raise SystemExit('the pinned hive has no install/make-release.sh: pin a hive commit with one install engine '
                         '(omega-flagship/omegahive#844)')
    pins = read_pins(hive)
    version = swipl_version(pins)
    janus = pins.get('JANUS_SWI_VERSION')
    out.mkdir(parents=True, exist_ok=True)
    commit = subprocess.run(['git', '-C', str(hive), 'rev-parse', 'HEAD'], check=True, capture_output=True,
                            text=True).stdout.strip()
    built = subprocess.run([sys.executable, '-I', 'scripts/setup_core.py', '--bundle', str(out / 'core.bundle'),
                            '--iter-bundles', str(out)], cwd=hive, check=True, capture_output=True, text=True)
    files = []
    for line in built.stdout.split():
        path = Path(line)
        if path.name == 'core.bundle':
            revision = json.loads((hive / 'core-dependency.json').read_text())['revision']
            path = path.rename(out / f'omega-core-{revision[:7]}.bundle')
        files.append(place(path, out, f'omega-flagship/omegahive@{commit} core-dependency.json'))
    petta_path, petta_origin = fetch_petta(hive, out)
    files.append(place(petta_path, out, petta_origin))
    if re.fullmatch(r'omegadesign-[0-9A-Za-z.+-]+\.zip', create.name) is None:
        raise SystemExit(f'the Create zip is named {create.name}, not omegadesign-<version>.zip')
    files.append(place(check_file(create), out, 'omega-flagship/omegadesign-app, the deploy pin\'s commit'))
    source = json.loads(CARRIED.read_text())['source']
    for path in sorted(carried_dir.glob('*.tgz')):
        files.append(place(check_file(path), out, f"{source['repository']} {source['release']} {source['asset']}"))
    names = [f'swipl-{version}-macos-arm64.tar.gz', f'swipl-{version}-linux-x86_64.tar.gz',
             f'janus_swi-{janus}-cp312-cp312-macosx_11_0_arm64.whl', f'janus_swi-{janus}-cp312-cp312-linux_x86_64.whl']
    for name in names:
        files.append(place(check_file(runtime / name), out, f'runtime release {runtime_key(hive)}'))
    (out / 'payload.list').write_text(''.join(f'{p}\n' for p in files))
    for path in files:
        print(path.name, sha256_file(path))
    return files


LINUX_MARKER = b'\n__OMEGAHIVE_PAYLOAD_BELOW__\n'


def same_payload(mac, windows, linux):
    """Check that the three files carry one payload: the Windows zip's omegahive.tar.gz and the tarball appended to
    omegahive-linux.sh are the same bytes, and the Mac zip's omegahive/ folder holds the same files with the same
    bytes. Returns the number of files."""
    with zipfile.ZipFile(windows) as archive:
        tars = [n for n in archive.namelist() if n.endswith('/omegahive/omegahive.tar.gz')]
        if len(tars) != 1:
            raise SystemExit(f'{Path(windows).name} does not hold one omegahive/omegahive.tar.gz')
        tarball = archive.read(tars[0])
    body = Path(linux).read_bytes()
    if body.count(LINUX_MARKER) != 1:
        raise SystemExit(f'{Path(linux).name} has no single payload marker')
    if body.split(LINUX_MARKER, 1)[1] != tarball:
        raise SystemExit(f'{Path(linux).name} and {Path(windows).name} carry different payload tarballs')
    common = {}
    with tarfile.open(fileobj=io.BytesIO(tarball), mode='r:gz') as archive:
        for member in archive.getmembers():
            if member.isfile():
                common[member.name] = hashlib.sha256(archive.extractfile(member).read()).hexdigest()
    mac_files = {}
    with zipfile.ZipFile(mac) as archive:
        for info in archive.infolist():
            parts = info.filename.split('/', 1)
            if len(parts) == 2 and parts[1].startswith('omegahive/') and not info.is_dir() \
                    and (info.external_attr >> 28) != 0o12:
                mac_files[parts[1]] = hashlib.sha256(archive.read(info)).hexdigest()
    differ = sorted(n for n in set(common) | set(mac_files) if common.get(n) != mac_files.get(n))
    if differ or not common:
        raise SystemExit(f'the Mac zip and the payload tarball differ: {", ".join(differ[:5]) or "empty payload"}')
    return len(common)


def main():
    command = sys.argv[1] if len(sys.argv) > 1 else ''
    if command == 'key':
        output(runtime_tag=runtime_key(argument('--hive')))
    elif command == 'carried':
        carried(argument('--dest'))
    elif command == 'same-payload':
        print(same_payload(argument('--mac'), argument('--windows'), argument('--linux')), 'files in one payload')
    elif command == 'check-pins':
        problems = deploy_mismatches(argument('--hive'), json.loads(Path(argument('--deploy')).read_text()),
                                     json.loads(Path(argument('--create')).read_text()))
        if problems:
            raise SystemExit('the deploy pin and the pinned hive disagree; the release carries what the hive pins, so '
                             'pin a hive commit whose install/macos/pins.sh has these:\n  ' + '\n  '.join(problems))
    elif command == 'payload':
        payload(argument('--hive'), argument('--runtime'), argument('--carried'), argument('--create'),
                argument('--out'))
    else:
        raise SystemExit(__doc__)


if __name__ == '__main__':
    main()
