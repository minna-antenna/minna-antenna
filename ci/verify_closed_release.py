"""A read-only rehearsal using the real inputs, verifier and formal closed ledger."""
import hashlib
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_closed(root, verifier_sha, policy_sha, deployment_sha):
    input_dir, verifier = root / 'inputs', root / 'verifier'
    trust = verifier / 'trust'
    require(digest(verifier / 'deployment_gate.py') == verifier_sha, 'verifier SHA-256 mismatch')
    require(digest(trust / 'policy.json') == policy_sha, 'trust policy SHA-256 mismatch')
    sys.path.insert(0, str(verifier))
    from deployment_gate import (
        Rejected, approved_inventory, canonical_tar, read_signed,
        verify, verify_proof, verify_sitemap, verify_tar,
    )

    registry = json.loads((input_dir / 'registry.json').read_bytes())
    inventory = json.loads((input_dir / 'inventory.json').read_bytes())
    policy = json.loads((trust / 'policy.json').read_bytes())
    require(registry['publication_allowed'] is False and registry['rights_clearance_complete'] is True
            and registry['draft'] is False and policy['active_approval_sha256'] is None,
            'rehearsal requires the formal closed candidate and no active approval')
    require(digest(trust / 'operator-pub.pem') == policy['operator_key_sha256']
            and policy['operator_key_sha256'] != policy['evidence_key_sha256'],
            'operator public key does not match the role-separated trust policy')
    require(digest(input_dir / 'inventory.json') == policy['sandbox']['inventory_sha256']
            and registry['review_candidate_sha256'] == inventory['source_candidate_sha256'],
            'formal registry, trust policy, and candidate inventory differ')
    proof, _ = read_signed(input_dir / 'sandbox-proof.json', input_dir / 'sandbox-proof.ed25519',
                           trust / 'evidence-pub.pem', policy['evidence_key_sha256'], 'private CI')
    verify_proof(proof, policy['sandbox'])
    backup, _ = read_signed(input_dir / 'backup-readback.json', input_dir / 'backup-readback.ed25519',
                            trust / 'evidence-pub.pem', policy['evidence_key_sha256'], 'backup readback')
    require(backup['backup_archive_sha256'] == inventory['source_candidate_sha256']
            and backup['restored_inventory_sha256'] == policy['sandbox']['inventory_sha256']
            and backup['backup_inventory_sha256'] == policy['sandbox']['inventory_sha256']
            and backup['protected_download_and_isolated_restore'] is True
            and backup['restored_files'] == 47 and backup['restored_legacy_paths'] == 0
            and backup['ci_evidence'] == {'run_id':proof['run_id'], 'sandbox_commit':proof['head_sha']},
            'signed backup evidence identifies a different candidate')
    files = approved_inventory(registry,inventory)
    bodies = {name:(input_dir / 'site' / name).read_bytes() for name in files}
    packed = canonical_tar(bodies)
    verify_sitemap(verify_tar(packed,files),files)
    with TemporaryDirectory(dir=root) as tmp:
        tar = Path(tmp) / 'artifact.tar'
        tar.write_bytes(packed)
        zip_path = Path(tmp) / 'transport.zip'
        with ZipFile(zip_path,'x') as archive:
            archive.write(tar,'artifact.tar')
        for phase, artifact, preupload in (('preupload',tar,True),('predeploy',zip_path,False)):
            try:
                verify(input_dir,artifact,deployment_sha,trust,pre_upload=preupload)
            except Rejected as exc:
                require(str(exc) == 'publication_allowed must be true', f'{phase} refused for an unexpected reason')
                print(f'{phase}: publication_allowed=false rejected')
            else:
                raise ValueError(f'{phase} unexpectedly accepted publication')
    print('Closed rehearsal passed: 47 files and signed evidence validated, neither phase authorized.')


if __name__ == '__main__':
    try:
        test_closed(Path(os.environ['RUNNER_TEMP']) / 'topic-kichi-release',
                    os.environ['TOPIC_KICHI_VERIFIER_SHA256'],os.environ['TOPIC_KICHI_TRUST_POLICY_SHA256'],
                    os.environ['GITHUB_SHA'])
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise SystemExit(f'Closed rehearsal failed: {exc}') from None
