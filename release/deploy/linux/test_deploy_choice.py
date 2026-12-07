import json
import tempfile
import unittest
from pathlib import Path

import deploy_choice
import pack_kit_archives


class ChooseTag(unittest.TestCase):
    def test_latest_is_the_newest_commit_date(self):
        lines = ['2026-12-01T00:00:00Z\tpr-102', '2026-12-03T00:00:00Z\tpr-104', '2026-12-02T00:00:00Z\tpr-103']
        self.assertEqual(deploy_choice.choose_tag(lines, 'latest', ''), 'pr-104')

    def test_previous_is_the_tag_before_latest(self):
        lines = ['2026-12-01T00:00:00Z\tpr-102', '2026-12-03T00:00:00Z\tpr-104', '2026-12-02T00:00:00Z\tpr-103']
        self.assertEqual(deploy_choice.choose_tag(lines, 'previous', ''), 'pr-103')

    def test_a_named_tag_overrides_the_choice(self):
        lines = ['2026-12-03T00:00:00Z\tpr-104', '2026-12-01T00:00:00Z\tpr-102']
        self.assertEqual(deploy_choice.choose_tag(lines, 'latest', 'pr-102'), 'pr-102')

    def test_previous_with_one_tag_stops(self):
        with self.assertRaises(SystemExit):
            deploy_choice.choose_tag(['2026-12-03T00:00:00Z\tpr-104'], 'previous', '')

    def test_an_unknown_name_stops(self):
        with self.assertRaises(SystemExit):
            deploy_choice.choose_tag(['2026-12-03T00:00:00Z\tpr-104'], 'latest', 'pr-9')

    def test_tags_on_main_skip_a_newer_tag_that_is_not_merged(self):
        names = ['pr-105', 'pr-104', 'pr-103']
        status = {'pr-105': 'diverged', 'pr-104': 'behind', 'pr-103': 'identical'}
        self.assertEqual(deploy_choice.tags_on_main(names, status.get, 1), ['pr-104'])
        self.assertEqual(deploy_choice.tags_on_main(names, status.get, 2), ['pr-104', 'pr-103'])

    def test_kept_order_is_not_tag_text_order(self):
        names = ['pr-100', 'pr-98']
        status = {'pr-100': 'identical', 'pr-98': 'behind'}
        self.assertEqual(deploy_choice.tags_on_main(names, status.get, 2), ['pr-100', 'pr-98'])

    def test_a_tag_that_is_not_pr_number_is_ignored(self):
        lines = ['2026-12-04T00:00:00Z\tpr-preview', '2026-12-03T00:00:00Z\tpr-104']
        self.assertEqual(deploy_choice.choose_tag(lines, 'latest', ''), 'pr-104')


class UiPin(unittest.TestCase):
    def test_accepts_the_digest_pin(self):
        image = 'ghcr.io/omega-flagship/omegahive-ui@sha256:' + 'a' * 64
        self.assertEqual(deploy_choice.ui_pin({'ui': {'image': image, 'api_version': '1.15'}}), (image, '1.15'))

    def test_rejects_a_moving_tag(self):
        with self.assertRaises(SystemExit):
            deploy_choice.ui_pin({'ui': {'image': 'ghcr.io/omega-flagship/omegahive-ui:pr-104', 'api_version': '1.15'}})


class PackageToken(unittest.TestCase):
    def test_the_pull_uses_a_second_token(self):
        import fetch_pinned_ui
        read, packages = fetch_pinned_ui.require_tokens(
            {'GH_TOKEN': 'read-token', 'GHCR_TOKEN': 'packages-token'})
        self.assertEqual(read, 'read-token')
        self.assertEqual(packages, 'packages-token')

    def test_a_missing_packages_token_names_that_secret(self):
        import fetch_pinned_ui
        with self.assertRaisesRegex(SystemExit, 'OMEGAHIVE_PACKAGES_TOKEN'):
            fetch_pinned_ui.require_tokens({'GH_TOKEN': 'read-token'})


class RuntimePin(unittest.TestCase):
    def test_accepts_the_staging_shape(self):
        pins = {'runtime': {'python': '3.12', 'swipl': '10.1.14', 'swipl_sha256': 'a' * 64,
                            'petta': 'b' * 40, 'janus_swi': '1.5.3'}}
        self.assertEqual(deploy_choice.runtime_pin(pins)['petta'], 'b' * 40)

    def test_rejects_another_python(self):
        pins = {'runtime': {'python': '3.11', 'swipl': '10.1.14', 'swipl_sha256': 'a' * 64,
                            'petta': 'b' * 40, 'janus_swi': '1.5.3'}}
        with self.assertRaises(SystemExit):
            deploy_choice.runtime_pin(pins)


class PackCreate(unittest.TestCase):
    def test_zip_uses_the_plugin_version_and_records_the_digest(self):
        root = Path(tempfile.mkdtemp())
        (root / 'plugin.json').write_text(json.dumps({'id': 'omegadesign', 'version': '0.4.22'}))
        ui = root / 'ui'
        ui.mkdir()
        (ui / 'bundle.lock.json').write_text('{}')
        (root / 'program.py').write_text('x = 1\n')
        dest = root / 'out.zip'
        meta = pack_kit_archives.pack_create(root, dest)
        self.assertEqual(meta['version'], '0.4.22')
        self.assertEqual(meta['prefix'], 'omegadesign-release/0.4.22/')
        self.assertTrue(meta['digest'].startswith('sha256:'))
        self.assertEqual(len(meta['lock_sha256']), 64)


class StampPins(unittest.TestCase):
    def test_rewrites_the_runtime_and_create_lines(self):
        import stamp_desktop
        text = '\n'.join([
            'SWIPL_TAG=V10.1.14', 'PETTA_COMMIT=' + 'a' * 40, 'PETTA_SHA256=' + '0' * 64,
            'JANUS_SWI_VERSION=1.5.3', 'OMEGADESIGN_VERSION=0.0.1', 'OMEGADESIGN_DIGEST=sha256:' + 'b' * 64,
            'OMEGADESIGN_LOCK_SHA256=' + 'c' * 64, ''])
        create = {'version': '0.4.22', 'digest': 'sha256:' + 'd' * 64, 'lock_sha256': 'e' * 64}
        out = stamp_desktop.patch_pins(text, create, '10.1.14', 'f' * 40, '1.5.3', lambda commit: '9' * 64)
        self.assertIn('SWIPL_TAG=V10.1.14', out)
        self.assertIn('PETTA_COMMIT=' + 'f' * 40, out)
        self.assertIn('PETTA_SHA256=' + '9' * 64, out)
        self.assertIn('JANUS_SWI_VERSION=1.5.3', out)
        self.assertIn('OMEGADESIGN_VERSION=0.4.22', out)

    def test_adds_the_create_settings_after_the_port(self):
        import stamp_desktop
        text = 'printf \'HIVE_PORT=%s\\n\' "$P" > "$OH/hive.env"\nfi\n'
        # The real command indents the printf. Build that shape.
        text = '  printf \'HIVE_PORT=%s\\n\' "$P" > "$OH/hive.env"\nfi\n'
        out = stamp_desktop.patch_command(text)
        self.assertIn('HIVE_APP_INSTALLS=', out)
        self.assertIn('HIVE_STUDIO_SESSIONS=on', out)
        self.assertEqual(out.count('HIVE_APP_INSTALLS='), 2)


class PackUi(unittest.TestCase):
    def test_records_the_image_commit_not_the_hive_tree(self):
        root = Path(tempfile.mkdtemp())
        dist = root / 'dist'
        dist.mkdir()
        (dist / 'index.html').write_text('<html></html>')
        image = 'ghcr.io/omega-flagship/omegahive-ui@sha256:' + 'c' * 64
        archive, manifest = pack_kit_archives.pack_ui(
            dist, 'a' * 40, 'b' * 40, f'copied /app/dist from {image} revision {"d" * 40}')
        body = json.loads(manifest)
        self.assertEqual(body['source_commit'], 'a' * 40)
        self.assertEqual(body['source_tree'], 'b' * 40)
        self.assertIn(image, body['built_with'])
        self.assertGreater(len(archive), 0)

    def test_rejects_a_symlink(self):
        root = Path(tempfile.mkdtemp())
        dist = root / 'dist'
        dist.mkdir()
        (dist / 'index.html').write_text('x')
        (dist / 'link').symlink_to('index.html')
        with self.assertRaises(SystemExit):
            pack_kit_archives.pack_ui(dist, 'a' * 40, 'b' * 40, 'copied /app/dist from somewhere')


class ReleaseId(unittest.TestCase):
    def test_each_deploy_tag_gets_its_own_linux_release_id(self):
        self.assertEqual(pack_kit_archives.release_id_for({'tag': 'pr-137'}), 'hive-pr-137')
        self.assertEqual(pack_kit_archives.release_id_for({'tag': 'pr-9'}), 'hive-pr-9')
        self.assertNotEqual(
            pack_kit_archives.release_id_for({'tag': 'pr-137'}),
            pack_kit_archives.release_id_for({'tag': 'pr-138'}))

    def test_a_pin_without_a_pr_tag_stops(self):
        for pin in ({}, {'tag': 'preview'}, {'tag': 'pr-0'}, {'tag': 137}):
            with self.subTest(pin=pin), self.assertRaises(SystemExit):
                pack_kit_archives.release_id_for(pin)


if __name__ == '__main__':
    unittest.main()
