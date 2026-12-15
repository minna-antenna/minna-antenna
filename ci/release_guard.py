"""Fail-closed checks for the proposed Pages workflow. No GitHub writes."""
import argparse
from datetime import date
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tarfile
import zipfile

REPOSITORY = 'minna-antenna/minna-antenna'
MAIN = 'refs/heads/main'
CONFIRMATION_PREFIX = 'PUBLISH topic-kichi.com '
WAIT_MINUTES = 5
REQUIRED_CHECK = 'candidate-merge-verified'
CHECK_APP_ID = 6191239
MAIN_RULESET_ID = 29392466
REVIEWED_INVENTORY_SHA256 = '53bac2913e7fb28f8972d0f7697fe1ce012f61c49bf77de7cb772430355710b1'
RECONSTRUCTED_DEPLOYMENT = (7998871939, 45175813493, 'c6e422bdaf4584320eefcc0ab5714b099c05d814')
RECONSTRUCTION_EVIDENCE = {
    'historical_git_bundle_sha256': 'c74556ab551ffdd78f02900be521d2588e0493051af9fa4df3d847d93b59fbc5',
    'historical_manifest_sha256': '66e3410096b0ddd14d3dc498b042c134bc2367ac7afcfc2353b4cfe7fdb05ca7',
    'public_http_comparison_sha256': '25d942948cf445f16640b23a20ae1bc52ada674623c529a20ebadffbbcce64',
}
RECONSTRUCTION_RISKS = {
    'original_pages_archive_unavailable',
    'historical_http_sample_only',
    'historical_222_paths_and_raw_52_excluded',
}
OLD_WORKFLOWS = {
    '.github/workflows/pages.yml', '.github/workflows/site.yml', '.github/workflows/news.yml'
}
MANUAL_WORKFLOW = '.github/workflows/pages-manual.yml'
PLATFORM_PAGES_WORKFLOW = 'dynamic/pages/pages-build-deployment'
ACTIVE_WORKFLOW_ALLOWLIST = {
    MANUAL_WORKFLOW, '.github/workflows/candidate-verify.yml',
    '.github/workflows/index-monitor.yml', PLATFORM_PAGES_WORKFLOW,
}
BUSY_STATUSES = ('requested', 'waiting', 'pending', 'queued', 'in_progress')

HEX40 = re.compile(r'[0-9a-f]{40}')
HEX64 = re.compile(r'[0-9a-f]{64}')
PUBLIC_PATH = re.compile(r'[A-Za-z0-9_-][A-Za-z0-9._-]*(/[A-Za-z0-9_-][A-Za-z0-9._-]*)*')
MAX_ARCHIVE_BYTES = 16 * 1024 * 1024


class Rejected(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Rejected(message)


def sha256(content):
    return hashlib.sha256(content).hexdigest()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, 'duplicate JSON key')
        result[key] = value
    return result


def read_json(path, expected_sha=None):
    content = path.read_bytes()
    if expected_sha is not None:
        require(HEX64.fullmatch(expected_sha) and sha256(content) == expected_sha,
                f'{path.name}: expected SHA-256 does not match')
    return json.loads(content, object_pairs_hook=unique_object)


def verify_context(env, checkout_sha, current_main):
    require(env.get('GITHUB_REPOSITORY') == REPOSITORY, 'unexpected repository')
    require(env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch', 'manual dispatch required')
    require(env.get('GITHUB_REF') == MAIN, 'main branch required')
    require(env.get('GITHUB_RUN_ATTEMPT') == '1', 'a fresh dispatch is required for each attempt')
    approved = env.get('APPROVED_COMMIT', '')
    require(HEX40.fullmatch(approved) and approved == env.get('GITHUB_SHA'),
            'selected SHA differs from the dispatch commit')
    require(approved == env.get('AUTHORIZED_COMMIT'), 'the repository approval does not authorize this commit')
    require(env.get('PUBLISH_CONFIRMATION') == CONFIRMATION_PREFIX + approved,
            'type the full publication confirmation for this commit')
    require(env.get('GITHUB_WORKFLOW_REF') == f'{REPOSITORY}/{MANUAL_WORKFLOW}@{MAIN}',
            'only the new manual workflow may authorize a deployment')
    require(approved == checkout_sha, 'checkout SHA differs from the dispatch commit')
    require(approved == current_main, 'main moved or could not be verified')


def verify_main_ruleset(ruleset, env):
    require(ruleset.get('id') == MAIN_RULESET_ID and ruleset.get('name') == 'protect-main-solo'
            and ruleset.get('enforcement') == 'active' and ruleset.get('target') == 'branch'
            and ruleset.get('conditions', {}).get('ref_name') == {'include': [MAIN], 'exclude': []},
            'main requires the active reviewed ruleset')
    # GitHub withholds bypass_actors from the read-only workflow token. A missing
    # field is NOT treated as an empty list. The repository owner must inspect
    # Settings > Rules > Rulesets and explicitly attest to no bypass actors.
    require(env.get('GITHUB_ACTOR') == 'minna-antenna'
            and env.get('RULESET_BYPASS_CONFIRMATION')
            == f'CONFIRM NO BYPASS ACTORS {MAIN_RULESET_ID} {env.get("APPROVED_COMMIT")}',
            'main bypass actors require an explicit owner review of the GitHub ruleset')
    # If the API does return bypass actors, a nonempty or malformed value fails.
    if 'bypass_actors' in ruleset:
        require(ruleset['bypass_actors'] == [],
                'main ruleset reports bypass actors or an invalid bypass list')


def verify_main_branch(branch, rules):
    require(branch.get('name') == 'main' and branch.get('protected') is True,
            'main is not protected')
    require(HEX40.fullmatch(branch.get('commit', {}).get('sha', '')), 'main SHA is not available')
    require(isinstance(rules, list), 'active branch rules unavailable')
    rules = [rule for rule in rules if rule.get('ruleset_id') == MAIN_RULESET_ID]
    rule_types = {rule.get('type') for rule in rules}
    require({'deletion', 'non_fast_forward'} <= rule_types,
            'active main rules must block deletion and force-push')
    require(any(rule.get('type') == 'pull_request'
                and rule.get('parameters', {}).get('required_approving_review_count') == 0
                for rule in rules), 'main requires a solo-compatible pull request rule')
    require(any(rule.get('type') == 'required_status_checks'
                and rule.get('parameters', {}).get('strict_required_status_checks_policy') is True
                and rule.get('parameters', {}).get('do_not_enforce_on_create') is False
                and any(check.get('context') == REQUIRED_CHECK
                        and check.get('integration_id') == CHECK_APP_ID
                        for check in rule.get('parameters', {}).get('required_status_checks', []))
                for rule in rules), 'main requires the strict dedicated-App merge check')
    return branch['commit']['sha']


def complete_api_list(response, key):
    rows = response.get(key)
    require(isinstance(rows, list) and type(response.get('total_count')) is int
            and response['total_count'] == len(rows), f'{key}: incomplete or unavailable GitHub listing')
    return rows


def verify_legacy_stopped(directory):
    pages = read_json(directory / 'pages.json')
    require(pages.get('build_type') == 'workflow' and pages.get('cname') == 'topic-kichi.com',
            'legacy stop requires the reviewed Pages source and custom domain')
    rows = complete_api_list(read_json(directory / 'workflows.json'), 'workflows')
    by_path = {}
    workflow_ids = set()
    for row in rows:
        path, ident, state = row.get('path'), row.get('id'), row.get('state')
        require(isinstance(path, str) and isinstance(state, str) and type(ident) is int
                and path not in by_path and ident > 0 and ident not in workflow_ids,
                'invalid or duplicate workflow identity')
        by_path[path] = row
        workflow_ids.add(ident)
        require(state != 'active' or path in ACTIVE_WORKFLOW_ALLOWLIST or path in OLD_WORKFLOWS,
                f'unreviewed active workflow: {path}')
    for path in sorted(OLD_WORKFLOWS):
        require(by_path.get(path, {}).get('state') == 'disabled_manually',
                f'legacy workflow is not confirmed disabled: {path}')
    blocked_paths = OLD_WORKFLOWS | {PLATFORM_PAGES_WORKFLOW}
    blocked_ids = {by_path[p]['id'] for p in blocked_paths if p in by_path}
    for status in BUSY_STATUSES:
        rows = complete_api_list(read_json(directory / f'runs-{status}.json'), 'workflow_runs')
        for row in rows:
            ident = row.get('workflow_id')
            require(type(ident) is int and ident in workflow_ids,
                    f'{status}: run has an unverified workflow identity')
            require(ident not in blocked_ids, f'{status}: legacy or dynamic Pages run is still present')


def verify_environment(environment, branches, pages):
    require(pages.get('build_type') == 'workflow' and pages.get('cname') == 'topic-kichi.com',
            'Pages source or custom domain differs from the reviewed configuration')
    require(environment.get('name') == 'github-pages'
            and environment.get('can_admins_bypass') is False,
            'github-pages environment must disallow administrator bypass')
    rules = environment.get('protection_rules', [])
    require(not any(rule.get('type') == 'required_reviewers' for rule in rules),
            'solo Pages environment must not require another reviewer')
    timers = [rule for rule in rules if rule.get('type') == 'wait_timer']
    require(len(timers) == 1 and timers[0].get('wait_timer') == WAIT_MINUTES,
            'github-pages must enforce the five-minute wait timer')
    require(environment.get('deployment_branch_policy') ==
            {'protected_branches': False, 'custom_branch_policies': True},
            'environment must use a custom branch policy')
    policies = branches.get('branch_policies', [])
    require(branches.get('total_count') == 1 and len(policies) == 1
            and policies[0].get('name') == 'main' and policies[0].get('type') == 'branch',
            'only the main branch may use the Pages environment')


def verify_recovery_record(record, proof, deployment, statuses, risk=None, env=None):
    """Validate either exact recovery or separately approved 47-file reconstruction."""
    require(record.get('repository') == REPOSITORY
            and record.get('environment') == 'github-pages', 'unexpected recovery record scope')
    deployment_id = record.get('production_deployment_id')
    run_id = record.get('production_run_id')
    commit = record.get('production_commit', '')
    require(type(deployment_id) is int and deployment_id > 0
            and type(run_id) is int and run_id > 0 and HEX40.fullmatch(commit),
            'missing recovery deployment ID, run ID or commit')
    for field in ('backup_archive_sha256', 'backup_inventory_sha256', 'restore_proof_sha256'):
        value = record.get(field, '')
        require(HEX64.fullmatch(value) and value != '0' * 64, f'missing verified recovery digest: {field}')
    require(proof.get('restore_result') == 'passed'
            and proof.get('restored_inventory_sha256') == record['backup_inventory_sha256'],
            'isolated restoration or original deployment identity is unverified')
    for field in ('production_deployment_id', 'production_run_id', 'production_commit',
                  'backup_archive_sha256', 'backup_inventory_sha256'):
        require(proof.get(field) == record[field], f'recovery proof differs from the record: {field}')
    if record.get('method') == 'verified_exact':
        require(record.get('schema') == 2 and proof.get('schema') == 1
                and proof.get('baseline_match') == 'exact_public_tree',
                'original deployment identity is unverified')
    else:
        verify_reconstructed_recovery(record, proof, risk, env or {})
    require(deployment.get('id') == deployment_id and deployment.get('sha') == commit
            and deployment.get('environment') == 'github-pages', 'recovery deployment identity mismatch')
    require(isinstance(statuses, list) and statuses and statuses[0].get('state') == 'success',
            'recovery deployment does not have a current success status')
    expected_log = f'https://github.com/{REPOSITORY}/actions/runs/{run_id}/job/'
    require(re.fullmatch(re.escape(expected_log) + r'[1-9][0-9]*',
                         statuses[0].get('log_url') or ''), 'recovery Actions run identity mismatch')


def recovery_risk_binding(commit, record_digest, risk_digest):
    return sha256(f'topic-kichi-conditional-recovery-v1\n{commit}\n{record_digest}\n{risk_digest}\n'.encode('ascii'))


def verify_reconstructed_recovery(record, proof, risk, env):
    require(record.get('method') == 'validated_reconstruction' and record.get('schema') == 3,
            'unrecognized or unverified recovery method')
    require(tuple(record[k] for k in ('production_deployment_id','production_run_id','production_commit'))
            == RECONSTRUCTED_DEPLOYMENT, 'reconstruction baseline differs from the reviewed incident')
    require(record.get('original_pages_archive_verified') is False
            and proof.get('original_pages_archive_verified') is False,
            'reconstruction must preserve the unverified original archive status')
    require(proof.get('schema') == 2 and proof.get('baseline_match') == 'observed_http_bodies_only'
            and proof.get('historical_http_matches') == 263
            and all(proof.get(key) == value for key, value in RECONSTRUCTION_EVIDENCE.items()),
            'historical reconstruction evidence is missing or differs from the recorded observations')
    restore_log_sha = proof.get('private_restore_log_sha256', '')
    require(HEX64.fullmatch(restore_log_sha) and restore_log_sha != '0' * 64,
            'private restoration log digest is missing')
    require(record['backup_inventory_sha256'] == REVIEWED_INVENTORY_SHA256
            and proof.get('restore_scope') == 'approved_candidate_47'
            and proof.get('restored_files') == 47
            and proof.get('excluded_legacy_paths') == 222
            and proof.get('restored_raw_paths') == 0,
            'alternative rollback scope must contain only the approved 47 files')
    require(isinstance(risk, dict) and risk.get('schema') == 1
            and risk.get('decision') == 'approved_for_cutover'
            and risk.get('approval_role') == 'repository_owner'
            and risk.get('scope') == 'approved_candidate_47'
            and risk.get('original_pages_archive_verified') is False,
            'separate owner risk approval is missing or incomplete')
    require(date.fromisoformat(risk.get('decision_date', '')).isoformat() == risk['decision_date'],
            'risk decision date is invalid')
    require(set(risk.get('accepted_risks', [])) == RECONSTRUCTION_RISKS,
            'required reconstruction risks were not expressly accepted')
    for key in ('production_deployment_id', 'backup_archive_sha256',
                'backup_inventory_sha256', 'restore_proof_sha256'):
        require(risk.get(key) == record[key], f'risk decision differs from verified evidence: {key}')
    approval = env.get('APPROVED_RECOVERY_RISK_BINDING_SHA256', '')
    expected = recovery_risk_binding(env['APPROVED_COMMIT'], env['REVIEWED_RECOVERY_SHA256'],
                                     record['risk_approval_sha256'])
    require(HEX64.fullmatch(approval) and approval == expected,
            'separate risk approval is not bound to this release commit and evidence')


def verify_reconstructed_bundle(record, proof, inventory, backup_readback_path):
    require(record.get('backup_archive_sha256') == inventory.get('source_candidate_sha256'),
            'reconstruction backup differs from the fixed candidate archive')
    evidence = read_json(backup_readback_path, proof['private_restore_log_sha256'])
    require(evidence.get('backup_archive_sha256') == record['backup_archive_sha256']
            and evidence.get('backup_inventory_sha256') == record['backup_inventory_sha256'],
            'reconstruction proof does not bind the signed backup readback')


def verify_release_flags(registry):
    require(registry.get('draft') is False, 'draft registry cannot authorize publication')
    require(registry.get('publication_allowed') is True, 'publication_allowed must be true')
    require(registry.get('rights_clearance_complete') is True,
            'rights_clearance_complete must be true')


def approved_inventory(registry, inventory):
    files = inventory['files']
    entries = registry['files']
    require(len(files) == 47 and
            sum(key.startswith('articles/') and key.endswith('.html') for key in files) == 14,
            'reviewed inventory must contain 47 files and 14 articles')
    require(files.keys() == entries.keys(), 'registry file set differs from reviewed inventory')
    require(len({key.casefold() for key in files}) == len(files), 'case-folded path collision')
    for name, item in files.items():
        require(PUBLIC_PATH.fullmatch(name), 'unsafe public path')
        entry = entries[name]
        require(entry.get('status') == 'approved', f'{name}: approval missing')
        require(entry.get('rights_status') == 'approved', f'{name}: rights approval missing')
        require(type(item.get('bytes')) is int and item['bytes'] > 0
                and HEX64.fullmatch(item.get('sha256', '')), f'{name}: invalid inventory record')
        require(type(entry.get('bytes')) is int and entry['bytes'] == item['bytes']
                and entry.get('sha256') == item['sha256'], f'{name}: registry mismatch')
    return files


def directory_set(files):
    return {parent.as_posix() for name in files for parent in Path(name).parents
            if parent != Path('.')}


def verify_content(name, content, item):
    require(len(content) == item['bytes'] and sha256(content) == item['sha256'],
            f'{name}: staged bytes differ from reviewed SHA-256 or size')


def verify_tree(root, files):
    require(root.is_dir() and not root.is_symlink(), 'public root must be a real directory')
    directories = directory_set(files)
    present = set()
    for path in root.rglob('*'):
        name = path.relative_to(root).as_posix()
        require(not path.is_symlink(), f'{name}: symbolic links are forbidden')
        if path.is_dir():
            require(name in directories, f'{name}: unexpected directory')
        else:
            require(name in files and path.is_file(), f'{name}: unexpected or non-regular file')
            require(path.stat().st_size == files[name]['bytes'], f'{name}: size mismatch')
            verify_content(name, path.read_bytes(), files[name])
            present.add(name)
    require(present == set(files), 'reviewed files are missing')


def stage_tree(source, destination, files):
    verify_tree(source, files)
    destination.mkdir(mode=0o755)
    for name, item in files.items():
        content = (source / name).read_bytes()
        verify_content(name, content, item)
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as staged:
            staged.write(content)
    verify_tree(destination, files)


def artifact_digest(metadata, name, artifact_id, run_id, commit):
    require(re.fullmatch(r'[1-9][0-9]*', artifact_id)
            and re.fullmatch(r'[1-9][0-9]*', run_id), 'invalid artifact or run ID')
    matches = [item for item in metadata.get('artifacts', []) if item.get('name') == name]
    require(metadata.get('total_count') == 1 and len(matches) == 1,
            'expected one artifact matching this run and name')
    item = matches[0]
    require(item.get('id') == int(artifact_id) and item.get('expired') is False,
            'unexpected or expired artifact')
    run = item.get('workflow_run') or {}
    require(run.get('id') == int(run_id) and run.get('head_sha') == commit,
            'artifact does not belong to this run and commit')
    digest = item.get('digest', '')
    require(isinstance(digest, str) and re.fullmatch(r'sha256:[0-9a-f]{64}', digest),
            'artifact digest unavailable')
    return digest[7:]


def verify_upload_digest(api_digest, upload_digest):
    require(HEX64.fullmatch(upload_digest) and api_digest == upload_digest,
            'artifact API digest differs from the immutable upload digest')


def verify_archive(path, expected_sha, files):
    require(path.stat().st_size <= MAX_ARCHIVE_BYTES, 'artifact ZIP exceeds size limit')
    content = path.read_bytes()
    require(sha256(content) == expected_sha, 'downloaded artifact digest mismatch')
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        members = archive.infolist()
        require(len(members) == 1 and members[0].filename == 'artifact.tar'
                and members[0].file_size <= MAX_ARCHIVE_BYTES, 'unexpected Pages ZIP layout')
        tar_bytes = archive.read(members[0])
    present = set()
    directories = directory_set(files) | {'.'}
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode='r:') as archive:
        seen = set()
        for member in archive:
            name = member.name
            if name.startswith('./'):
                name = name[2:]
            require(name not in seen, 'duplicate artifact member')
            seen.add(name)
            if member.isdir():
                require(name in directories, f'{name}: unexpected artifact directory')
            else:
                require(name in files and member.isfile(),
                        f'{name}: unexpected artifact file or link')
                require(member.size == files[name]['bytes'], f'{name}: artifact size mismatch')
                with archive.extractfile(member) as stream:
                    verify_content(name, stream.read(), files[name])
                present.add(name)
    require(present == set(files), 'artifact is missing reviewed files')


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument('--preflight', type=Path, help='directory containing GitHub API responses')
    parser.add_argument('--checkout-sha')
    parser.add_argument('--registry', type=Path)
    parser.add_argument('--inventory', type=Path)
    parser.add_argument('--recovery-record', type=Path)
    parser.add_argument('--restore-proof', type=Path)
    parser.add_argument('--risk-approval', type=Path)
    parser.add_argument('--backup-readback', type=Path)
    parser.add_argument('--source', type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--candidate-only', action='store_true')
    mode.add_argument('--legacy-only', action='store_true')
    mode.add_argument('--stage', type=Path)
    mode.add_argument('--artifact', type=Path)
    args = parser.parse_args()
    if args.legacy_only:
        require(args.preflight, 'GitHub responses are required to verify the old stop')
        verify_legacy_stopped(args.preflight)
        print('Verified legacy work is stopped; no setting was changed')
        return
    require(all((args.registry, args.inventory, args.source)), 'registry, inventory and source are required')
    if not args.candidate_only:
        require(all((args.preflight, args.checkout_sha, args.recovery_record, args.restore_proof)),
                'the deploy preflight requires checkout, GitHub and recovery evidence')
        verify_main_ruleset(read_json(args.preflight / 'main-ruleset.json'), os.environ)
        main_sha = verify_main_branch(read_json(args.preflight / 'main.json'),
                                      read_json(args.preflight / 'main-rules.json'))
        verify_context(os.environ, args.checkout_sha, main_sha)
        verify_environment(read_json(args.preflight / 'environment.json'),
                           read_json(args.preflight / 'branches.json'),
                           read_json(args.preflight / 'pages.json'))
        verify_legacy_stopped(args.preflight)

    inventory = read_json(args.inventory, REVIEWED_INVENTORY_SHA256)
    if args.candidate_only:
        registry = read_json(args.registry)
        files = approved_inventory(registry, inventory)
        verify_tree(args.source, files)
        print(f'Candidate integrity verified for {len(files)} files')
        return

    registry = read_json(args.registry, os.environ.get('APPROVED_REGISTRY_SHA256', ''))
    verify_release_flags(registry)
    files = approved_inventory(registry, inventory)

    recovery_sha = os.environ.get('REVIEWED_RECOVERY_SHA256', '')
    require(HEX64.fullmatch(recovery_sha) and recovery_sha == os.environ.get('VERIFIED_RECOVERY_SHA256'),
            'recovery record differs from the configured verified digest')
    recovery = read_json(args.recovery_record, recovery_sha)
    proof = read_json(args.restore_proof, recovery.get('restore_proof_sha256', ''))
    risk = None
    if recovery.get('method') == 'validated_reconstruction':
        risk_sha = recovery.get('risk_approval_sha256', '')
        require(args.risk_approval and HEX64.fullmatch(risk_sha), 'separate risk approval record is required')
        risk = read_json(args.risk_approval, risk_sha)
        require(args.backup_readback, 'signed backup readback is required for reconstruction')
        verify_reconstructed_bundle(recovery, proof, inventory, args.backup_readback)
    verify_recovery_record(recovery, proof, read_json(args.preflight / 'recovery-deployment.json'),
                           read_json(args.preflight / 'recovery-statuses.json'), risk, os.environ)
    if args.stage:
        stage_tree(args.source, args.stage, files)
    else:
        verify_tree(args.source, files)
        digest = artifact_digest(read_json(args.preflight / 'artifacts.json'),
                                 os.environ['ARTIFACT_NAME'], os.environ['ARTIFACT_ID'],
                                 os.environ['GITHUB_RUN_ID'], os.environ['GITHUB_SHA'])
        verify_upload_digest(digest, os.environ.get('ARTIFACT_UPLOAD_SHA256', ''))
        verify_archive(args.artifact, digest, files)
    print(f'Verified {len(files)} public files for {os.environ["GITHUB_SHA"]}')


if __name__ == '__main__':
    try:
        run()
    except (ValueError, TypeError, KeyError, OSError, tarfile.TarError, zipfile.BadZipFile) as error:
        sys.exit(f'Deployment blocked: {error}')
