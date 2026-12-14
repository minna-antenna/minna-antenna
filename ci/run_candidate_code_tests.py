"""Run CI code regressions with temporary synthetic data in a public checkout."""
import argparse
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ci import candidate_ci
from ci.candidate_files import require, sha256
from ci.test_candidate_ci import CASES, CandidateTests


def write_fixture(root):
    routes = ('index.html', 'about.html', 'contact.html', 'privacy.html',
              'articles/bitcoin-halving.html',
              *(f'articles/synthetic-{i:02}.html' for i in range(13)))
    urls = ''.join(
        f'<url><loc>https://topic-kichi.com/{"" if route == "index.html" else route}</loc></url>'
        for route in routes
    )
    files = {route: b'<p>Synthetic CI fixture.</p>\n' for route in routes}
    files['sitemap.xml'] = (
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'
    ).encode()
    files['articles/shared.css'] = b'/* Synthetic CI fixture. */\n'
    files.update({f'assets/synthetic-{i:02}.txt': b'Synthetic CI fixture.\n'
                  for i in range(27)})

    inventory = {}
    for name, content in files.items():
        path = root / 'site' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        inventory[name] = {'bytes': len(content), 'sha256': sha256(content)}

    archive_id = sha256(b'synthetic archive identifier')
    source_id = sha256(b'synthetic source registry identifier')
    manifest = {'source_candidate_sha256': archive_id, 'files': inventory}
    registry = {
        'draft': True,
        'publication_allowed': False,
        'rights_clearance_complete': False,
        'review_candidate_sha256': archive_id,
        'projection_source_registry_sha256': source_id,
        'files': {name: dict(item, status='approved', rights_status='approved')
                  for name, item in inventory.items()},
    }
    review = root / 'release-review'
    review.mkdir()
    manifest_bytes = json.dumps(manifest, sort_keys=True).encode()
    registry_bytes = json.dumps(registry, sort_keys=True).encode()
    (review / 'candidate-files.json').write_bytes(manifest_bytes)
    (review / 'candidate-registry.json').write_bytes(registry_bytes)
    return {
        'ROOT': root, 'REVIEWED_INVENTORY_SHA256': sha256(manifest_bytes),
        'REGISTRY_SHA256': sha256(registry_bytes), 'SOURCE_REGISTRY_SHA256': source_id,
    }


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expected-commit', required=True)
    candidate_ci.verify_checkout(parser.parse_args().expected_commit)

    tests = unittest.defaultTestLoader.loadTestsFromTestCase(CandidateTests)
    expected = {f'{CandidateTests.__module__}.{CandidateTests.__name__}.{case}' for case in CASES}
    require(len(CASES) == len(expected) == tests.countTestCases() == 9
            and {test.id() for test in tests} == expected,
            'the nine required CI code regressions must be present')

    with tempfile.TemporaryDirectory(prefix='topic-kichi-ci-code-') as directory:
        with patch.multiple(candidate_ci, **write_fixture(Path(directory))):
            print('CI code regressions with synthetic fixtures only.', flush=True)
            result = unittest.TextTestRunner(verbosity=2).run(tests)

    require(result.testsRun == len(expected) and result.wasSuccessful()
            and not result.skipped and not result.expectedFailures,
            'required CI code regressions failed, were skipped, or did not run')


if __name__ == '__main__':
    run()
