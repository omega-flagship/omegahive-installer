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


if __name__ == '__main__':
    unittest.main()
