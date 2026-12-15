"""Write the deterministic Pages tar accepted by the signature verifier."""

import argparse
import io
from pathlib import Path
import tarfile

from release_guard import (
    MAX_ARCHIVE_BYTES,
    REVIEWED_INVENTORY_SHA256,
    read_json,
    require,
    verify_content,
    verify_tree,
)


def pack(source, files, destination):
    verify_tree(source, files)
    directories = {'.'}
    for name in files:
        parts = name.split('/')
        directories.update('./' + '/'.join(parts[:i]) for i in range(1, len(parts)))
    with destination.open('xb') as output:
        with tarfile.open(fileobj=output, mode='w', format=tarfile.USTAR_FORMAT) as archive:
            for name in sorted(directories):
                member = tarfile.TarInfo('./' if name == '.' else name + '/')
                member.type = tarfile.DIRTYPE
                member.mode = 0o755
                archive.addfile(member)
            for name, item in sorted(files.items()):
                # Check the bytes again after checking the whole staged tree.
                with (source / name).open('rb') as stream:
                    data = stream.read(item['bytes'] + 1)
                verify_content(name, data, item)
                member = tarfile.TarInfo('./' + name)
                member.mode = 0o644
                member.size = len(data)
                # TarInfo uses zero for time and IDs and empty owner/group names.
                archive.addfile(member, io.BytesIO(data))
    require(destination.stat().st_size <= MAX_ARCHIVE_BYTES, 'Pages tar exceeds size limit')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--site', type=Path, required=True)
    parser.add_argument('--inventory', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    inventory = read_json(args.inventory, REVIEWED_INVENTORY_SHA256)
    pack(args.site, inventory['files'], args.output)


if __name__ == '__main__':
    main()
