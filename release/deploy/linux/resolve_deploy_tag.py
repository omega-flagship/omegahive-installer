#!/usr/bin/env python3
"""Resolve one pr-<n> on omegahive-deploy main, and write that tag's pins.json.

Reads TAG from the environment. PACK_NEWEST_ON_MAIN=1, used by the pull-request
check only, takes the first tag whose commit is on main. There is no latest or
previous choice: this repository has no live installer to roll back. GH_TOKEN
must already be set. Writes /tmp/pins.json and appends tag, number, and commit
to GITHUB_OUTPUT when that variable is set.
"""
import json
import os
import re
import subprocess
import sys

from deploy_choice import TAG, ordered_tags, runtime_pin, tags_on_main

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
        raise SystemExit('GH_TOKEN is not set (workflows set it from OMEGAHIVE_INSTALLER_READ_TOKEN)')
    lines = gh(
        'graphql', '--paginate',
        '-f', 'owner=omega-flagship', '-f', 'name=omegahive-deploy',
        '-f', 'query=' + QUERY, '-q', JQ,
    ).splitlines()
    named = (os.environ.get('TAG') or '').strip()
    def on_main(name):
        return gh(
            f'repos/omega-flagship/omegahive-deploy/compare/refs/heads/main...refs/tags/{name}',
            '-q', '.status',
        ).strip()
    names = ordered_tags(lines)
    if named:
        if TAG.fullmatch(named) is None or named not in names:
            raise SystemExit(f'a change is pr-<number> on omegahive-deploy; got {named!r}')
        compared = on_main(named)
        if compared not in ('identical', 'behind'):
            raise SystemExit(f'{named} is not on omegahive-deploy main ({compared})')
        tag = named
    elif os.environ.get('PACK_NEWEST_ON_MAIN') == '1':
        # The pull-request check has no dialog. Take the first kept name. Do not
        # sort again: equal dates ordered by tag text swap pr-100 and pr-98.
        merged = tags_on_main(names, on_main, 1)
        if not merged:
            raise SystemExit('no pr-<n> tag is on omegahive-deploy main')
        tag = merged[0]
    else:
        raise SystemExit('a pr-<number> tag is required')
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
