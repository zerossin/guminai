"""Build two private, data-free Python archives from an explicit local source revision."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parent
FILES = {
    'check-peer.pyz': ('check_peer.py', 'storage_boundary.py'),
    'storage-peer.pyz': ('storage_peer.py', 'storage_boundary.py', 'db.py', 'runtime_paths.py'),
}


def git(*args):
    return subprocess.run(['git', '--no-replace-objects', '-C', ROOT, *args], check=True, capture_output=True,
                          env={'PATH': '/usr/bin:/bin', 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_NO_LAZY_FETCH': '1',
                               'GIT_ALLOW_PROTOCOL': ''}, timeout=10).stdout


def build(revision, destination):
    if not re.fullmatch('[a-f0-9]{40}', revision) or git('cat-file', '-t', revision) != b'commit\n':
        raise ValueError('Expected full local commit')
    archives = {}
    for name, files in FILES.items():
        stream = BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            for path in files:
                metadata = git('ls-tree', revision, '--', path)
                if not metadata.startswith(b'100644 blob ') or not metadata.endswith(('\t'+path+'\n').encode()):
                    raise ValueError('Unexpected storage source')
                body = git('cat-file', 'blob', revision+':'+path)
                if not 0 < len(body) <= 128 * 1024:
                    raise ValueError('Unexpected storage source size')
                compile(body, path, 'exec')
                entry = zipfile.ZipInfo('__main__.py' if path == files[0] else path)
                entry.create_system = 3
                entry.external_attr = 0o100444 << 16
                archive.writestr(entry, body)
        archives[name] = stream.getvalue()
    destination.mkdir(mode=0o700)
    result = {'revision': revision, 'archives': {}}
    for name, data in archives.items():
        with (destination/name).open('xb') as out:
            out.write(data)
        result['archives'][name] = sha256(data).hexdigest()
    return result


if __name__ == '__main__':
    rev, output = sys.argv[1:]
    print(json.dumps(build(rev, Path(output)), sort_keys=True))
