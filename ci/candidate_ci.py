"""Verify the closed release candidate and fresh local test results."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

from ci.candidate_files import (
    HEX40, REVIEWED_INVENTORY_SHA256, Rejected, approved_inventory,
    read_json, require, verify_tree,
)

ROOT = Path(__file__).resolve().parent.parent
REGISTRY_SHA256 = '5519d0d31cec50e8d3820e7e19be433bba9b22809d9d9068ceb16351243776c0'
SOURCE_REGISTRY_SHA256 = 'ea0aeaebc3d6a5fed9d9ba227878ca1fbb1948cdf9144ff4151f5eaa40f3baba'


def read_candidate(root):
    inventory = read_json(root / 'release-review/candidate-files.json', REVIEWED_INVENTORY_SHA256)
    registry = read_json(root / 'release-review/candidate-registry.json', REGISTRY_SHA256)
    require(registry.get('draft') is True, 'this CI requires the isolated draft registry')
    require(registry.get('publication_allowed') is False, 'publication_allowed must be false in bootstrap CI')
    require(registry.get('rights_clearance_complete') is False,
            'rights_clearance_complete must be false in bootstrap CI')
    require(registry.get('projection_source_registry_sha256') == SOURCE_REGISTRY_SHA256,
            'the validation ledger differs from the reviewed approval source')
    require(inventory['source_candidate_sha256'] == registry['review_candidate_sha256'],
            'the inventory and the candidate registry identify different archives')
    files = approved_inventory(registry, inventory)
    verify_tree(root / 'site', files)
    return files


def verify_sitemap(root, files):
    sitemap = ElementTree.parse(root / 'site/sitemap.xml').getroot()
    namespace = '{http://www.sitemaps.org/schemas/sitemap/0.9}'
    require(sitemap.tag == namespace + 'urlset', 'unexpected sitemap root')
    routes = []
    for node in sitemap.findall(f'{namespace}url/{namespace}loc'):
        url = urlsplit(node.text or '')
        require(url.scheme == 'https' and url.netloc == 'topic-kichi.com'
                and url.path.startswith('/') and not url.query and not url.fragment,
                'unexpected sitemap URL')
        routes.append(unquote(url.path)[1:] or 'index.html')
    expected = {name for name in files if name.startswith('articles/') and name.endswith('.html')}
    expected.update(('index.html', 'about.html', 'contact.html', 'privacy.html'))
    require(len(routes) == len(expected) == 18 and set(routes) == expected,
            'the sitemap must list the 18 approved article and site routes exactly once')
    return len(routes)


def verify_checkout(expected, root=ROOT):
    require(HEX40.fullmatch(expected), 'expected checkout must be a full lower-case commit SHA')
    actual = subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'],
                                     text=True).strip()
    require(actual == expected, 'actual checkout differs from the expected GitHub commit')
    return actual


def record(report):
    print(json.dumps(report, sort_keys=True))
    destination = os.environ.get('GITHUB_STEP_SUMMARY')
    if destination:
        with Path(destination).open('a', encoding='utf-8') as f:
            f.write('### candidate-integrity\n\n```json\n')
            f.write(json.dumps(report, indent=2, sort_keys=True) + '\n```\n')


def run():
    from ci.test_candidate_ci import CandidateTests, CASES

    parser = argparse.ArgumentParser()
    parser.add_argument('--expected-commit', required=True)
    args = parser.parse_args()
    report = {'commit': args.expected_commit, 'passed': False}
    try:
        report['commit'] = verify_checkout(args.expected_commit)
        files = read_candidate(ROOT)
        report.update(files=len(files), sitemap_urls=verify_sitemap(ROOT, files),
                      inventory_sha256=REVIEWED_INVENTORY_SHA256, registry_sha256=REGISTRY_SHA256,
                      publication_allowed=False, rights_clearance_complete=False)
        expected = {f'{CandidateTests.__module__}.{CandidateTests.__name__}.{case}' for case in CASES}
        tests = unittest.defaultTestLoader.loadTestsFromTestCase(CandidateTests)
        require({test.id() for test in tests} == expected, 'the required regression tests differ from the reviewed cases')
        result = unittest.TextTestRunner(verbosity=2).run(tests)
        report.update(tests_expected=len(expected), tests_run=result.testsRun,
                      tests_failed=len(result.failures), tests_errored=len(result.errors),
                      tests_skipped=len(result.skipped), tests_expected_failures=len(result.expectedFailures),
                      tests_unexpected_successes=len(result.unexpectedSuccesses))
        require(result.testsRun == len(expected) and result.wasSuccessful()
                and not result.skipped and not result.expectedFailures,
                'required regressions failed, were skipped, or did not run')
        report['passed'] = True
    except (Rejected, ValueError, TypeError, KeyError, OSError, subprocess.CalledProcessError,
            ElementTree.ParseError) as error:
        report['error'] = str(error)
    record(report)
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    sys.exit(run())
