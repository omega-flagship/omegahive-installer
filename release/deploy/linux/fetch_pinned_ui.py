#!/usr/bin/env python3
"""Copy /app/dist out of the omegahive-ui image named by pins.json.

The bytes are the image's files. This does not run npm. The image reference
must be the pin's digest. After the pull, that digest has to be on the local
image, and org.omega.api-version has to equal ui.api_version. The UI commit is
the image label org.opencontainers.image.revision, and its tree comes from
omegahive-ui. GH_TOKEN reads that repository. GHCR_TOKEN is the only value
sent to docker login.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from deploy_choice import ui_pin


def argument(flag):
    args = sys.argv[1:]
    if flag not in args:
        return None
    return args[args.index(flag) + 1]


def run(command, **kwargs):
    result = subprocess.run(command, **kwargs)
    if result.returncode != 0:
        raise SystemExit(f'command failed: {command[0]}')
    return result


def require_tokens(environ):
    """The repository read and the package pull are different credentials."""
    read_token = environ.get('GH_TOKEN', '')
    packages_token = environ.get('GHCR_TOKEN', '')
    if not read_token:
        raise SystemExit('GH_TOKEN is not set (workflows set it from OMEGAHIVE_INSTALLER_READ_TOKEN)')
    if not packages_token:
        raise SystemExit('OMEGAHIVE_PACKAGES_TOKEN is not set')
    return read_token, packages_token


def gh_user(env):
    result = subprocess.run(
        ['gh', 'api', 'user', '--jq', '.login'],
        text=True, capture_output=True, env=env)
    login = result.stdout.strip()
    if result.returncode != 0 or not login or '\n' in login:
        raise SystemExit(
            'OMEGAHIVE_PACKAGES_TOKEN cannot name its GitHub user, so it cannot log in to ghcr.io')
    return login


def main():
    pins_path = argument('--pins')
    dest = argument('--dest')
    out = argument('--out')
    if not pins_path or not dest or not out:
        raise SystemExit('usage: fetch_pinned_ui.py --pins pins.json --dest DIR --out ui-source.json')
    read_token, packages_token = require_tokens(os.environ)
    pins = json.loads(Path(pins_path).read_text())
    image, api = ui_pin(pins)
    env = os.environ.copy()
    env['GH_TOKEN'] = read_token
    registry = os.environ.copy()
    registry['GH_TOKEN'] = packages_token
    login = gh_user(registry)
    entered = subprocess.run(
        ['docker', 'login', 'ghcr.io', '-u', login, '--password-stdin'],
        input=packages_token.encode(), capture_output=True)
    if entered.returncode != 0:
        raise SystemExit(
            'docker login to ghcr.io failed. OMEGAHIVE_PACKAGES_TOKEN needs permission to pull '
            'ghcr.io/omega-flagship/omegahive-ui. This workflow does not create that token.')
    run(['docker', 'pull', image])
    inspected = subprocess.run(
        ['docker', 'image', 'inspect', image], text=True, capture_output=True)
    if inspected.returncode != 0 or not inspected.stdout.strip():
        raise SystemExit('docker did not inspect the pulled UI image')
    info = json.loads(inspected.stdout)[0]
    digests = info.get('RepoDigests') or []
    if image not in digests:
        raise SystemExit('the pulled image digest is not the pin')
    labels = (info.get('Config') or {}).get('Labels') or {}
    if labels.get('org.omega.api-version') != api:
        raise SystemExit(
            f"the image api-version label is {labels.get('org.omega.api-version')!r}, the pin is {api!r}")
    revision = labels.get('org.opencontainers.image.revision') or ''
    if len(revision) != 40 or any(c not in '0123456789abcdef' for c in revision):
        raise SystemExit('the image has no omegahive-ui commit label')
    tree = subprocess.run(
        ['gh', 'api', f'repos/omega-flagship/omegahive-ui/commits/{revision}',
         '--jq', '.commit.tree.sha'],
        text=True, capture_output=True, env=env)
    source_tree = tree.stdout.strip()
    if tree.returncode != 0 or len(source_tree) != 40:
        raise SystemExit(
            'the read token cannot read omega-flagship/omegahive-ui, '
            'or the image revision is not a commit there')
    target = Path(dest)
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    created = subprocess.run(['docker', 'create', image], text=True, capture_output=True)
    if created.returncode != 0 or not created.stdout.strip():
        raise SystemExit('docker did not create a container from the UI image')
    container = created.stdout.strip()
    try:
        copied = subprocess.run(['docker', 'cp', f'{container}:/app/dist', str(target)])
        if copied.returncode != 0:
            raise SystemExit('the UI image has no /app/dist')
    finally:
        subprocess.run(['docker', 'rm', container], capture_output=True)
    if os.geteuid() != 0:
        owned = subprocess.run(['sudo', 'chown', '-R', f'{os.getuid()}:{os.getgid()}', str(target)])
        if owned.returncode != 0:
            raise SystemExit('could not take ownership of the copied UI dist')
    for dirpath, dirnames, filenames in os.walk(target, followlinks=False):
        for name in dirnames + filenames:
            path = Path(dirpath) / name
            if path.is_symlink():
                raise SystemExit(f'the UI image contains a symlink: {path}')
    if not (target / 'index.html').is_file():
        raise SystemExit('the UI image dist has no index.html')
    built = f'copied /app/dist from {image} revision {revision}'
    body = {
        'commit': revision,
        'tree': source_tree,
        'built_with': built,
        'image': image,
    }
    Path(out).write_text(json.dumps(body) + '\n')
    print(revision, source_tree)


if __name__ == '__main__':
    main()
