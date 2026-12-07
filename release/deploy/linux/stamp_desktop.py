#!/usr/bin/env python3
"""Write the tag's runtime and Create pin into the Mac and Windows zips.

The hive scripts are archived from the pinned commit, so this edits the built
zips: pins.sh, and the two hive.env lines every install must set. A new PeTTa
commit is written with the sha256 of its codeload tarball. A SWI-Prolog or
janus-swi pin other than the hive's stops the build: the prebuilt bundle, the
wheel, and SWIPL_COMMIT belong to the hive commit.
"""
import hashlib
import io
import json
import re
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

CREATE_ENV = r'''
# Create (omegadesign) on every install, the same settings staging writes.
if ! grep -q '^HIVE_APP_INSTALLS=' "$OH/hive.env" 2>/dev/null; then
  printf '%s\n' 'HIVE_APP_INSTALLS={"omegadesign":{"placement":"swarm","use_in":["foundation_create_code"]}}' >> "$OH/hive.env"
fi
if ! grep -q '^HIVE_STUDIO_SESSIONS=' "$OH/hive.env" 2>/dev/null; then
  printf '%s\n' 'HIVE_STUDIO_SESSIONS=on' >> "$OH/hive.env"
fi
'''
ANCHOR = "  printf 'HIVE_PORT=%s\\n' \"$P\" > \"$OH/hive.env\"\nfi\n"


def argument(flag):
    args = sys.argv[1:]
    if flag not in args:
        raise SystemExit(f'missing {flag}')
    return args[args.index(flag) + 1]


def assign(text, name, value):
    pattern = re.compile('^' + name + '=.*$', re.M)
    if pattern.search(text) is None:
        raise SystemExit(f'pins.sh has no {name}')
    return pattern.sub(f'{name}={value}', text, count=1)


def current(text, name):
    match = re.search('^' + name + '=(.*)$', text, re.M)
    if match is None:
        raise SystemExit(f'pins.sh has no {name}')
    return match.group(1).strip('"\'')


def petta_sha256(commit):
    """sha256 of GitHub's codeload tarball of PeTTa at commit, the bytes Install OmegaHive.command fetches."""
    if re.fullmatch(r'[0-9a-f]{40}', commit) is None:
        raise SystemExit(f'the PeTTa pin {commit!r} is not a commit')
    url = f'https://codeload.github.com/trueagi-io/PeTTa/tar.gz/{commit}'
    with urllib.request.urlopen(url, timeout=120) as response:
        return hashlib.sha256(response.read()).hexdigest()


def patch_pins(text, create, swipl, petta, janus, petta_digest=petta_sha256):
    # The SWI-Prolog commit, the prebuilt bundle's file name, and the janus wheel's file name are fixed by the hive
    # commit, so a runtime pin that differs needs a hive commit that carries it, not a rewrite here.
    if current(text, 'SWIPL_TAG') != 'V' + swipl:
        raise SystemExit(f"the deploy pin asks for SWI-Prolog {swipl}, but the pinned hive's installer is for "
                         f"{current(text, 'SWIPL_TAG')[1:]}; pin a hive commit with that SWI-Prolog")
    if current(text, 'JANUS_SWI_VERSION') != janus:
        raise SystemExit(f"the deploy pin asks for janus-swi {janus}, but the pinned hive's installer is for "
                         f"{current(text, 'JANUS_SWI_VERSION')}; pin a hive commit with that janus-swi")
    if current(text, 'PETTA_COMMIT') != petta:
        text = assign(text, 'PETTA_COMMIT', petta)
        text = assign(text, 'PETTA_SHA256', petta_digest(petta))
    text = assign(text, 'OMEGADESIGN_VERSION', create['version'])
    text = assign(text, 'OMEGADESIGN_DIGEST', create['digest'])
    text = assign(text, 'OMEGADESIGN_LOCK_SHA256', create['lock_sha256'])
    return text


def patch_command(text):
    if 'HIVE_APP_INSTALLS=' in text and 'foundation_create_code' in text:
        return text
    if ANCHOR not in text:
        raise SystemExit('the installer command has no HIVE_PORT write')
    return text.replace(ANCHOR, ANCHOR + CREATE_ENV, 1)


def patch_bytes(name, body, create, swipl, petta, janus):
    if name.endswith('install/macos/pins.sh'):
        return patch_pins(body.decode(), create, swipl, petta, janus).encode()
    if name.endswith('install/macos/Install OmegaHive.command'):
        return patch_command(body.decode()).encode()
    return None


def rewrite_zip(path, create, swipl, petta, janus):
    path = Path(path)
    original = zipfile.ZipFile(path)
    members = []
    tar_name = None
    tar_bytes = None
    for info in original.infolist():
        if info.filename.endswith('omegahive.tar.gz.sha256'):
            continue
        data = original.read(info)
        if info.filename.endswith('omegahive.tar.gz') and not info.is_dir():
            data = rewrite_tar(data, create, swipl, petta, janus)
            tar_name = info.filename
            tar_bytes = data
        else:
            changed = patch_bytes(info.filename, data, create, swipl, petta, janus)
            if changed is not None:
                data = changed
        members.append((info, data))
    original.close()
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, 'w') as out:
        for info, data in members:
            kept = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            kept.external_attr = info.external_attr
            kept.compress_type = info.compress_type
            out.writestr(kept, data)
        if tar_name is not None:
            digest = hashlib.sha256(tar_bytes).hexdigest()
            out.writestr(tar_name + '.sha256', f'{digest}  {Path(tar_name).name}\n')
    path.write_bytes(raw.getvalue())


def rewrite_tar(data, create, swipl, petta, janus):
    source = tarfile.open(fileobj=io.BytesIO(data), mode='r:gz')
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode='w:gz') as out:
        for member in source.getmembers():
            extracted = source.extractfile(member) if member.isfile() else None
            body = extracted.read() if extracted is not None else b''
            changed = patch_bytes(member.name, body, create, swipl, petta, janus) if member.isfile() else None
            if changed is None:
                if member.isfile():
                    member.size = len(body)
                    out.addfile(member, io.BytesIO(body))
                else:
                    out.addfile(member)
            else:
                member.size = len(changed)
                out.addfile(member, io.BytesIO(changed))
    source.close()
    return raw.getvalue()


def main():
    create = json.loads(Path(argument('--create')).read_text())
    swipl = argument('--swipl')
    petta = argument('--petta')
    janus = argument('--janus')
    for flag in ('--mac', '--win'):
        rewrite_zip(argument(flag), create, swipl, petta, janus)
        print(flag, 'stamped')


if __name__ == '__main__':
    main()
