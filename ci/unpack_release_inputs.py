"""Materialize a pinned private handoff beneath an empty runner directory."""
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import stat
import sys
from zipfile import BadZipFile, ZipFile

LIMIT = 16 * 1024 * 1024
INPUTS = {
    'inputs/registry.json', 'inputs/inventory.json',
    'inputs/backup-readback.json', 'inputs/backup-readback.ed25519',
    'inputs/sandbox-proof.json', 'inputs/sandbox-proof.ed25519',
}
FUTURE_APPROVAL = {
    'inputs/operator-approval.json', 'inputs/operator-approval.ed25519',
    'inputs/recovery-record.json', 'inputs/restore-proof.json', 'inputs/recovery-risk-approval.json',
}
VERIFIER = {
    'verifier/deployment_gate.py', 'verifier/trust/policy.json',
    'verifier/trust/evidence-pub.pem', 'verifier/trust/operator-pub.pem',
    'verifier/trusted_validator/ci/__init__.py',
    'verifier/trusted_validator/ci/candidate_ci.py',
    'verifier/trusted_validator/ci/candidate_files.py',
    'verifier/trusted_validator/ci/test_candidate_ci.py',
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def require_safe_name(name):
    path = PurePosixPath(name)
    require(path.parts and path.as_posix() == name and not path.is_absolute() and '..' not in path.parts
            and all(re.fullmatch(r'[A-Za-z0-9._-]+', part) for part in path.parts),
            'unsafe bundle entry')
    return path


def unpack(source, digest, destination):
    require(re.fullmatch(r'[a-f0-9]{64}', digest), 'invalid bundle SHA-256')
    with source.open('rb') as stream:
        data = stream.read(LIMIT + 1)
    require(len(data) <= LIMIT and hashlib.sha256(data).hexdigest() == digest,
            'private bundle SHA-256 mismatch or size limit exceeded')
    with ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        require(len(entries) <= 100 and sum(e.file_size for e in entries) <= LIMIT, 'bundle limits exceeded')
        names = set()
        for entry in entries:
            require_safe_name(entry.filename)
            folded = entry.filename.casefold()
            require(folded not in names, 'duplicate or case-colliding archive entry')
            names.add(folded)
            require(not entry.is_dir() and not entry.flag_bits & 1
                    and stat.S_IFMT(entry.external_attr >> 16) in (0, stat.S_IFREG),
                    'invalid non-regular or encrypted bundle member')
        files = json.loads(archive.read('inputs/inventory.json'))['files']
        require(len(files) == 47, 'candidate inventory must have exactly 47 files')
        site = {'inputs/site/' + require_safe_name(name).as_posix() for name in files}
        actual = set(archive.namelist())
        require((INPUTS | VERIFIER | site) <= actual <= (INPUTS | VERIFIER | site | FUTURE_APPROVAL),
                'private bundle file set differs')
        destination.mkdir(mode=0o700)
        for entry in entries:
            target = destination / entry.filename
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with target.open('xb') as stream:
                stream.write(archive.read(entry))


if __name__ == '__main__':
    try:
        unpack(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]))
    except (BadZipFile, OSError, TypeError, ValueError, KeyError) as exc:
        raise SystemExit(f'Private input rejected: {exc}') from None
    print('Pinned private release input materialized.')
