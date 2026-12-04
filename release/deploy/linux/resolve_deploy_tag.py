#!/usr/bin/env python3
"""Resolve latest, previous, or one pr-<n>, and write that tag's pins.json.

Reads VERSION and SPECIFIC from the environment. GH_TOKEN must already be set.
Writes /tmp/pins.json, including the chosen tag, and appends tag, number, and
commit to GITHUB_OUTPUT when that variable is set.
"""
import json
import os
import re
import subprocess
import sys

from deploy_choice import choose_tag, ordered_tags, runtime_pin, tags_on_main

QUERY = '''
query($owner: String!, $name: String!, $endCursor: String) {
  repository(owner: $owner, name: $name) {
    refs(refPrefix: "refs/tags/", query: "pr-", first: 100, after: $endCursor) {
      pageInfo { hasNextPage endCursor }
      nodes {
        name
        target {
          ... on Tag { target { ... on Commit { committedDate } } }
          ... on Commit { committedDate }
        }
      }
    }
  }
}
'''
JQ = ('.data.repository.refs.nodes[]'
      ' | (.target.target.committedDate // .target.committedDate // empty) as $d'
      ' | "\\($d)\\t\\(.name)"')


def gh(*args):
    result = subprocess.run(['gh', 'api', *args], text=True, capture_output=True)
    if result.returncode != 0:
        sys.stderr.write(result.stderr)
        raise SystemExit('GitHub did not answer for omegahive-deploy')
    return result.stdout


def main():
    if not os.environ.get('GH_TOKEN'):
        raise SystemExit('OMEGAHIVE_READ_TOKEN is not set')
    lines = gh(
        'graphql', '--paginate',
        '-f', 'owner=omega-flagship', '-f', 'name=omegahive-deploy',
        '-f', 'query=' + QUERY, '-q', JQ,
    ).splitlines()
    version = os.environ.get('VERSION', 'latest')
    specific = os.environ.get('SPECIFIC', '')
    def on_main(name):
        status = gh(
            f'repos/omega-flagship/omegahive-deploy/compare/refs/heads/main...refs/tags/{name}',
            '-q', '.status',
        ).strip()
        return status
    if (specific or '').strip():
        tag = choose_tag(lines, version, specific)
        compared = on_main(tag)
        if compared not in ('identical', 'behind'):
            raise SystemExit(f'{tag} is not on omegahive-deploy main ({compared})')
    else:
        needed = 2 if version == 'previous' else 1
        merged = tags_on_main(ordered_tags(lines), on_main, needed)
        tag = choose_tag([f'2000-01-01T00:00:00Z\t{name}' for name in merged], version, '')
    encoded = gh(
        f'repos/omega-flagship/omegahive-deploy/contents/pins.json?ref={tag}',
        '--jq', '.content',
    )
    import base64
    pins = json.loads(base64.b64decode(encoded))
    pins['tag'] = tag
    path = '/tmp/pins.json'
    with open(path, 'w') as handle:
        json.dump(pins, handle)
    commit = pins['repos']['omegahive']['commit']
    design = pins['repos']['omegadesign-app']['commit']
    if re.fullmatch(r'[a-f0-9]{40}', commit) is None:
        raise SystemExit('the deploy pin has no hive commit')
    if re.fullmatch(r'[a-f0-9]{40}', design) is None:
        raise SystemExit('the deploy pin has no Create commit')
    runtime = runtime_pin(pins)
    number = tag.split('-', 1)[1]
    print(tag, commit, design)
    output = os.environ.get('GITHUB_OUTPUT')
    if output:
        with open(output, 'a') as handle:
            handle.write(
                f"tag={tag}\nnumber={number}\ncommit={commit}\ndesign={design}\n"
                f"swipl={runtime['swipl']}\nswipl_sha256={runtime['swipl_sha256']}\n"
                f"petta={runtime['petta']}\njanus={runtime['janus_swi']}\n")


if __name__ == '__main__':
    main()
