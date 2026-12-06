import hashlib
import io
import json
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

import desktop_inputs

PINS = '''SWIPL_TAG=V10.1.14
SWIPL_COMMIT=69775434c8226897626b226aefcc8266499f1e2e
PETTA_COMMIT=ae66fa8e41dcd5539d614706bd4e5cfb34f9608d
PETTA_SHA256=de1e2474b902895f5373fc833ed45341f16e0d283ae957ccb323df42200ce397
JANUS_SWI_VERSION=1.5.3
MICROMAMBA_VERSION=2.10.0-0
OMEGA_TOOLS_COMMIT=4e57d67e0d4b133b4f25deb029d60e6219145889
OMEGADESIGN_VERSION=0.4.22
OMEGADESIGN_DIGEST=sha256:aa
OMEGADESIGN_LOCK_SHA256=bb
'''
CREATE = {'version': '0.4.22', 'digest': 'sha256:aa', 'lock_sha256': 'bb'}
DEPLOY = {'runtime': {'swipl': '10.1.14', 'janus_swi': '1.5.3', 'petta': 'ae66fa8e41dcd5539d614706bd4e5cfb34f9608d'},
          'repos': {'omega-tools': {'commit': '4e57d67e0d4b133b4f25deb029d60e6219145889'}}}
SETUP_CORE = '''import pathlib, sys
args = sys.argv[1:]
core = pathlib.Path(args[args.index('--bundle') + 1])
core.write_bytes(b'core')
print(core)
iters = pathlib.Path(args[args.index('--iter-bundles') + 1])
for name in ('iter-c8325de.bundle', 'iter-metta-dc456de.bundle'):
    (iters / name).write_bytes(name.encode())
    print(iters / name)
'''


def hive(root, pins=PINS):
    root = Path(root)
    (root / 'install/macos/locks').mkdir(parents=True)
    (root / 'install/macos/pins.sh').write_text(pins)
    for name in desktop_inputs.RUNTIME_INPUTS:
        (root / name).write_text('#!/bin/bash\n')
    for role in ('tools', 'py', 'deps'):
        for platform in ('osx-arm64', 'linux-64'):
            (root / f'install/macos/locks/bundle-{role}-{platform}.txt').write_text(role + platform)
    (root / 'install/macos/locks/conda-osx-arm64.txt').write_text('not a bundle lock')
    (root / 'core-dependency.json').write_text(json.dumps({'revision': 'a6bd77859fa326b43bf924e6b65d327d17204376'}))
    return root


class DeployPins(unittest.TestCase):
    def test_a_deploy_pin_that_matches_the_hive_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(desktop_inputs.deploy_mismatches(hive(tmp), DEPLOY, CREATE), [])

    def test_each_difference_is_named(self):
        deploy = json.loads(json.dumps(DEPLOY))
        deploy['repos']['omega-tools']['commit'] = '575c5ffee0db8571d26099188ec3f1c9d1cb881f'
        deploy['runtime']['petta'] = 'f' * 40
        with tempfile.TemporaryDirectory() as tmp:
            problems = desktop_inputs.deploy_mismatches(hive(tmp), deploy, dict(CREATE, version='0.4.30'))
        self.assertEqual([p.split(':')[0] for p in problems], ['PeTTa', 'Tools', 'Create'])
        self.assertIn('575c5ffee0db8571d26099188ec3f1c9d1cb881f', problems[1])


class Payload(unittest.TestCase):
    def build(self, tmp):
        tmp = Path(tmp)
        root = hive(tmp / 'hive')
        (root / 'install/make-release.sh').write_text('#!/bin/sh\n')
        (root / 'scripts').mkdir()
        (root / 'scripts/setup_core.py').write_text(SETUP_CORE)
        subprocess.run(['git', 'init', '-q', str(root)], check=True)
        subprocess.run(['git', '-C', str(root), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q',
                        '--allow-empty', '-m', 'hive'], check=True)
        runtime, carried = tmp / 'runtime', tmp / 'carried'
        runtime.mkdir()
        carried.mkdir()
        for name in ('swipl-10.1.14-macos-arm64.tar.gz', 'swipl-10.1.14-linux-x86_64.tar.gz',
                     'janus_swi-1.5.3-cp312-cp312-macosx_11_0_arm64.whl', 'janus_swi-1.5.3-cp312-cp312-linux_x86_64.whl'):
            (runtime / name).write_bytes(name.encode())
            desktop_inputs.write_checksum(runtime / name)
        for name in ('omegacode-309df.tgz', 'omega-tools-4e57d67.tgz'):
            (carried / name).write_bytes(name.encode())
            desktop_inputs.write_checksum(carried / name)
        create = tmp / 'omegadesign-0.4.22.zip'
        create.write_bytes(b'create')
        desktop_inputs.write_checksum(create)
        return root, runtime, carried, create, tmp / 'out'

    def fetch_petta(self, root, out):
        path = Path(out) / 'petta-ae66fa8.tar.gz'
        path.write_bytes(b'petta')
        return path, 'trueagi-io/PeTTa@ae66fa8e41dcd5539d614706bd4e5cfb34f9608d'

    def test_every_file_lands_with_its_checksum_and_origin(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = self.build(tmp)
            files = desktop_inputs.payload(*args, fetch_petta=self.fetch_petta)
            out = args[-1]
            listed = (out / 'payload.list').read_text().split()
            self.assertEqual([Path(p).name for p in listed], [p.name for p in files])
            self.assertEqual(sorted(p.name for p in files), sorted([
                'omega-core-a6bd778.bundle', 'iter-c8325de.bundle', 'iter-metta-dc456de.bundle', 'petta-ae66fa8.tar.gz',
                'omegadesign-0.4.22.zip', 'omegacode-309df.tgz', 'omega-tools-4e57d67.tgz',
                'swipl-10.1.14-macos-arm64.tar.gz', 'swipl-10.1.14-linux-x86_64.tar.gz',
                'janus_swi-1.5.3-cp312-cp312-macosx_11_0_arm64.whl', 'janus_swi-1.5.3-cp312-cp312-linux_x86_64.whl']))
            for path in files:
                self.assertEqual(desktop_inputs.check_file(path), path)
                self.assertTrue(Path(str(path) + '.origin').read_text().strip())
            self.assertIn('trueagi-io/PeTTa@', (out / 'petta-ae66fa8.tar.gz.origin').read_text())

    def test_a_changed_runtime_file_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, runtime, carried, create, out = self.build(tmp)
            (runtime / 'swipl-10.1.14-linux-x86_64.tar.gz').write_bytes(b'other')
            with self.assertRaises(SystemExit):
                desktop_inputs.payload(root, runtime, carried, create, out, fetch_petta=self.fetch_petta)

    def test_a_hive_without_the_one_engine_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, runtime, carried, create, out = self.build(tmp)
            (root / 'install/make-release.sh').unlink()
            with self.assertRaisesRegex(SystemExit, 'one install engine'):
                desktop_inputs.payload(root, runtime, carried, create, out, fetch_petta=self.fetch_petta)


class SamePayload(unittest.TestCase):
    FILES = {'omegahive/a.txt': b'a', 'omegahive/install/b.sh': b'b'}

    def build(self, tmp, mac_files=FILES, linux_tail=None):
        tmp = Path(tmp)
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode='w:gz') as archive:
            for name, body in self.FILES.items():
                info = tarfile.TarInfo(name)
                info.size = len(body)
                archive.addfile(info, io.BytesIO(body))
        tarball = raw.getvalue()
        with zipfile.ZipFile(tmp / 'mac.zip', 'w') as archive:
            archive.writestr('Omega Hive v1/Install Omega.command', '#!/bin/sh\n')
            for name, body in mac_files.items():
                archive.writestr('Omega Hive v1/' + name, body)
        with zipfile.ZipFile(tmp / 'win.zip', 'w') as archive:
            archive.writestr('Omega Hive v1/omegahive/omegahive.tar.gz', tarball)
        (tmp / 'linux.sh').write_bytes(b'#!/bin/sh\nexit 0\n__OMEGAHIVE_PAYLOAD_BELOW__\n' + (linux_tail or tarball))
        return tmp / 'mac.zip', tmp / 'win.zip', tmp / 'linux.sh'

    def test_one_payload_in_three_files_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(desktop_inputs.same_payload(*self.build(tmp)), 2)

    def test_another_linux_tarball_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(SystemExit, 'different payload tarballs'):
                desktop_inputs.same_payload(*self.build(tmp, linux_tail=b'other'))

    def test_a_changed_mac_file_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            changed = dict(self.FILES, **{'omegahive/a.txt': b'changed'})
            with self.assertRaisesRegex(SystemExit, 'omegahive/a.txt'):
                desktop_inputs.same_payload(*self.build(tmp, mac_files=changed))


class RuntimeKey(unittest.TestCase):
    def test_the_key_follows_the_build_inputs_only(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            first = desktop_inputs.runtime_key(hive(a))
            second = desktop_inputs.runtime_key(hive(b, pins=PINS.replace('0.4.22', '0.4.30')))
        self.assertEqual(first, second)
        self.assertTrue(first.startswith('runtime-swipl-10.1.14-'))

    def test_a_changed_lock_changes_the_key(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            first = desktop_inputs.runtime_key(hive(a))
            root = hive(b)
            (root / 'install/macos/locks/bundle-py-osx-arm64.txt').write_text('changed')
            self.assertNotEqual(first, desktop_inputs.runtime_key(root))

    def test_a_changed_swipl_pin_changes_the_key(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            first = desktop_inputs.runtime_key(hive(a))
            second = desktop_inputs.runtime_key(hive(b, pins=PINS.replace('69775434', '00000000')))
        self.assertNotEqual(first, second)


class CheckFile(unittest.TestCase):
    def test_a_matching_sidecar_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'a.tgz'
            path.write_bytes(b'abc')
            desktop_inputs.write_checksum(path)
            self.assertEqual(desktop_inputs.check_file(path), path)

    def test_changed_bytes_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'a.tgz'
            path.write_bytes(b'abc')
            desktop_inputs.write_checksum(path)
            path.write_bytes(b'abd')
            with self.assertRaises(SystemExit):
                desktop_inputs.check_file(path)

    def test_a_sidecar_naming_another_file_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'a.tgz'
            path.write_bytes(b'abc')
            Path(tmp, 'a.tgz.sha256').write_text(hashlib.sha256(b'abc').hexdigest() + '  b.tgz\n')
            with self.assertRaises(SystemExit):
                desktop_inputs.check_file(path)

    def test_a_missing_file_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit):
                desktop_inputs.check_file(Path(tmp) / 'missing.tgz')


class Carried(unittest.TestCase):
    def test_the_pins_name_code_and_tools_of_the_pinned_installer(self):
        spec = json.loads(desktop_inputs.CARRIED.read_text())
        self.assertEqual([row['name'] for row in spec['files']], ['omegacode-309df.tgz', 'omega-tools-4e57d67.tgz'])
        for row in spec['files'] + [spec['source']]:
            self.assertRegex(row['sha256'], r'\A[0-9a-f]{64}\Z')


if __name__ == '__main__':
    unittest.main()
