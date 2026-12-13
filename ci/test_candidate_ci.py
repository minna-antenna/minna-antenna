"""Focused CI regressions. All mutations are made to temporary copies."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from ci import candidate_ci as ci
from ci.candidate_files import Rejected, sha256

CASES = (
    'test_exact_candidate_and_sitemap',
    'test_missing_file_is_rejected',
    'test_extra_file_is_rejected',
    'test_changed_bytes_with_same_size_are_rejected',
    'test_symlink_is_rejected',
    'test_changed_manifest_is_rejected',
    'test_changed_registry_is_rejected',
    'test_open_or_unapproved_registry_is_rejected_even_with_review_digest_updated',
    'test_wrong_commit_is_rejected',
)


class CandidateTests(unittest.TestCase):
    def fixture(self):
        temporary = tempfile.TemporaryDirectory(prefix='topic-kichi-ci-fixture-')
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        for directory in ('release-review', 'site'):
            shutil.copytree(ci.ROOT / directory, root / directory)
        return root

    def test_exact_candidate_and_sitemap(self):
        files = ci.read_candidate(ci.ROOT)
        self.assertEqual(len(files), 47)
        self.assertEqual(ci.verify_sitemap(ci.ROOT, files), 18)

    def test_missing_file_is_rejected(self):
        root = self.fixture()
        (root / 'site/articles/shared.css').unlink()
        with self.assertRaisesRegex(Rejected, 'files are missing'):
            ci.read_candidate(root)

    def test_extra_file_is_rejected(self):
        root = self.fixture()
        (root / 'site/articles/unreviewed.txt').write_text('synthetic extra')
        with self.assertRaisesRegex(Rejected, 'unexpected or non-regular file'):
            ci.read_candidate(root)

    def test_changed_bytes_with_same_size_are_rejected(self):
        root = self.fixture()
        path = root / 'site/index.html'
        path.write_bytes(b'Z' + path.read_bytes()[1:])
        with self.assertRaisesRegex(Rejected, 'reviewed SHA-256 or size'):
            ci.read_candidate(root)

    def test_symlink_is_rejected(self):
        root = self.fixture()
        path = root / 'site/articles/shared.css'
        path.unlink()
        path.symlink_to('./bitcoin-halving.html')
        with self.assertRaisesRegex(Rejected, 'symbolic links are forbidden'):
            ci.read_candidate(root)

    def test_changed_manifest_is_rejected(self):
        root = self.fixture()
        f = root / 'release-review/candidate-files.json'
        with f.open('ab') as stream:
            stream.write(b'\n')
        with self.assertRaisesRegex(Rejected, 'expected SHA-256'):
            ci.read_candidate(root)

    def test_changed_registry_is_rejected(self):
        root = self.fixture()
        f = root / 'release-review/candidate-registry.json'
        with f.open('ab') as stream:
            stream.write(b'\n')
        with self.assertRaisesRegex(Rejected, 'expected SHA-256'):
            ci.read_candidate(root)

    def test_open_or_unapproved_registry_is_rejected_even_with_review_digest_updated(self):
        root = self.fixture()
        f = root / 'release-review/candidate-registry.json'
        original = f.read_bytes()
        for flag, value, reason in (
            ('publication_allowed', True, 'publication_allowed must be false'),
            ('rights_clearance_complete', True, 'rights_clearance_complete must be false'),
            ('draft', False, 'isolated draft registry'),
            ('status', 'pending', 'approval missing'),
            ('rights_status', 'pending', 'rights approval missing'),
        ):
            registry = json.loads(original)
            target = registry['files']['index.html'] if flag in ('status','rights_status') else registry
            target[flag] = value
            content = json.dumps(registry).encode()
            f.write_bytes(content)
            with self.subTest(flag=flag), patch.object(ci, 'REGISTRY_SHA256', sha256(content)):
                with self.assertRaisesRegex(Rejected, reason):
                    ci.read_candidate(root)

    def test_wrong_commit_is_rejected(self):
        with self.assertRaisesRegex(Rejected, 'full lower-case commit'):
            ci.verify_checkout('bad-ref')
        with self.assertRaisesRegex(Rejected, 'actual checkout differs'):
            ci.verify_checkout('0' * 40)
