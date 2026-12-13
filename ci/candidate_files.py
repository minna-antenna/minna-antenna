"""Read-only candidate verification extracted from the tested Sandbox implementation."""
import hashlib
import json
from pathlib import Path
import re

REVIEWED_INVENTORY_SHA256 = 'd6b96113bce2ef788aff30d6ecb50087ec6fbad7dcafa5e2b7e8d882b8f62669'
HEX40 = re.compile(r'[0-9a-f]{40}')
HEX64 = re.compile(r'[0-9a-f]{64}')
PUBLIC_PATH = re.compile(r'[A-Za-z0-9_-][A-Za-z0-9._-]*(/[A-Za-z0-9_-][A-Za-z0-9._-]*)*')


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
