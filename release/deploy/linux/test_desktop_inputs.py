import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import desktop_inputs
import stamp_desktop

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
COMMAND = '''case "$(uname -s)/$(uname -m)" in
  Darwin/arm64)
    SWI_BUNDLE=$SCRIPT_DIR/swipl-10.1.14-macos-arm64.tar.gz
    JANUS_WHEEL=$SCRIPT_DIR/janus_swi-$JANUS_VERSION-cp312-cp312-macosx_11_0_arm64.whl ;;
  Linux/x86_64)
    SWI_BUNDLE=$SCRIPT_DIR/swipl-10.1.14-linux-x86_64.tar.gz
    JANUS_WHEEL=$SCRIPT_DIR/janus_swi-$JANUS_VERSION-cp312-cp312-linux_x86_64.whl ;;
esac
CODE_TARBALL=$SCRIPT_DIR/omegacode-309df.tgz
'''
CREATE = {'version': '0.4.30', 'digest': 'sha256:cc', 'lock_sha256': 'dd'}


def hive(root, pins=PINS, command=COMMAND):
    root = Path(root)
    (root / 'install/macos/locks').mkdir(parents=True)
    (root / 'install/macos/pins.sh').write_text(pins)
    (root / 'install/macos/Install OmegaHive.command').write_text(command)
    for name in desktop_inputs.RUNTIME_INPUTS:
        (root / name).write_text('#!/bin/bash\n')
    for role in ('tools', 'py', 'deps'):
        for platform in ('osx-arm64', 'linux-64'):
            (root / f'install/macos/locks/bundle-{role}-{platform}.txt').write_text(role + platform)
    (root / 'install/macos/locks/conda-osx-arm64.txt').write_text('not a bundle lock')
    (root / 'core-dependency.json').write_text(json.dumps({'revision': 'a6bd77859fa326b43bf924e6b65d327d17204376'}))
    return root


class InstallerNames(unittest.TestCase):
    def test_names_come_from_the_installer_and_pins(self):
        with tempfile.TemporaryDirectory() as tmp:
            names = desktop_inputs.installer_names(hive(tmp))
        self.assertEqual(names, {
            'mac_swipl': 'swipl-10.1.14-macos-arm64.tar.gz',
            'mac_janus': 'janus_swi-1.5.3-cp312-cp312-macosx_11_0_arm64.whl',
            'linux_swipl': 'swipl-10.1.14-linux-x86_64.tar.gz',
            'linux_janus': 'janus_swi-1.5.3-cp312-cp312-linux_x86_64.whl',
            'code': 'omegacode-309df.tgz',
            'tools': 'omega-tools-4e57d67.tgz',
            'core': 'omega-core-a6bd778.bundle',
        })

    def test_a_bundle_name_for_another_swipl_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = hive(tmp, pins=PINS.replace('V10.1.14', 'V10.1.15'))
            with self.assertRaises(SystemExit):
                desktop_inputs.installer_names(root)

    def test_an_installer_without_code_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = hive(tmp, command=COMMAND.replace('CODE_TARBALL', 'OTHER'))
            with self.assertRaises(SystemExit):
                desktop_inputs.installer_names(root)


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


class StampPins(unittest.TestCase):
    def never(self, commit):
        raise AssertionError('no download for an unchanged PeTTa pin')

    def test_the_same_runtime_changes_only_create(self):
        text = stamp_desktop.patch_pins(PINS, CREATE, '10.1.14', 'ae66fa8e41dcd5539d614706bd4e5cfb34f9608d', '1.5.3',
                                        self.never)
        self.assertIn('OMEGADESIGN_VERSION=0.4.30\n', text)
        self.assertIn('SWIPL_COMMIT=69775434c8226897626b226aefcc8266499f1e2e\n', text)
        self.assertIn('PETTA_SHA256=de1e2474b902895f5373fc833ed45341f16e0d283ae957ccb323df42200ce397\n', text)

    def test_a_new_petta_writes_its_sha256(self):
        commit = 'f' * 40
        text = stamp_desktop.patch_pins(PINS, CREATE, '10.1.14', commit, '1.5.3', lambda c: 'e' * 64)
        self.assertIn(f'PETTA_COMMIT={commit}\n', text)
        self.assertIn('PETTA_SHA256=' + 'e' * 64 + '\n', text)

    def test_another_swipl_stops(self):
        with self.assertRaises(SystemExit):
            stamp_desktop.patch_pins(PINS, CREATE, '10.1.15', 'ae66fa8e41dcd5539d614706bd4e5cfb34f9608d', '1.5.3',
                                     self.never)

    def test_another_janus_stops(self):
        with self.assertRaises(SystemExit):
            stamp_desktop.patch_pins(PINS, CREATE, '10.1.14', 'ae66fa8e41dcd5539d614706bd4e5cfb34f9608d', '1.5.4',
                                     self.never)


if __name__ == '__main__':
    unittest.main()
