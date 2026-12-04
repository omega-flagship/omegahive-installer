"""Choose one omegahive-deploy pr-<n> tag, and check the UI image pin.

latest is the newest tag. previous is the tag immediately before that one in the
same order. A named pr-<number> overrides both. Order is the tag commit's date,
newest first, matching the hive deploy's tag list. This module does not read the
staging deploy log: previous here is not "what was live on the server".
"""
import re

UI_IMAGE = re.compile(r'\Aghcr\.io/omega-flagship/omegahive-ui@sha256:[0-9a-f]{64}\Z')
API_VERSION = re.compile(r'\A(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\Z')
TAG = re.compile(r'\Apr-[1-9][0-9]*\Z')
TAG_LINE = re.compile(r'\A(\S+)\t(pr-[1-9][0-9]*)\Z')


def ordered_tags(lines):
    """Tag names, newest commit date first. Equal dates sort by name, descending."""
    found = []
    for line in lines:
        match = TAG_LINE.match(line.strip())
        if match:
            found.append((match.group(1), match.group(2)))
    found.sort(reverse=True)
    seen = set()
    names = []
    for _date, name in found:
        if name in seen:
            continue
        seen.add(name)
        names.append(name)
    return names


def choose_tag(lines, version, specific):
    specific = (specific or '').strip()
    names = ordered_tags(lines)
    if specific:
        if TAG.fullmatch(specific) is None:
            raise SystemExit(f'a change is pr-<number>; got {specific!r}')
        if specific not in names:
            raise SystemExit(f'no tag {specific}')
        return specific
    if version == 'latest':
        if not names:
            raise SystemExit('no merged pr-<n> tag')
        return names[0]
    if version == 'previous':
        if len(names) < 2:
            raise SystemExit('the newest tag is the only one, so there is no previous')
        return names[1]
    raise SystemExit(f'version must be latest or previous (got {version!r})')


def ui_pin(pins):
    """Return (image, api_version) or stop. The image is one digest, not a tag."""
    ui = pins.get('ui') if isinstance(pins, dict) else None
    if not isinstance(ui, dict):
        raise SystemExit('pins.json has no ui object')
    image = ui.get('image')
    api = ui.get('api_version')
    if not isinstance(image, str) or UI_IMAGE.fullmatch(image) is None:
        raise SystemExit(
            'ui.image is not ghcr.io/omega-flagship/omegahive-ui@sha256:<64 hex>')
    if not isinstance(api, str) or API_VERSION.fullmatch(api) is None:
        raise SystemExit('ui.api_version is not MAJOR.MINOR')
    return image, api
