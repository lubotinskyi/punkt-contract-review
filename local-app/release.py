"""Public version and a non-secret local build identity for the Windows launcher."""
from hashlib import sha256
from pathlib import Path

VERSION = '1.0.0-rc.2'
ROOT = Path(__file__).resolve().parent


def build_id(root=ROOT):
    files = [*sorted((root/'app').glob('*.py')), root/'release.py', root/'run.py',
             root/'web/index.html', root/'web/style.css', root/'web/app.js',
             root/'app/policy_metadata.json', root/'app/windows-ocr.ps1']
    checksum = sha256()
    for path in files:
        checksum.update(path.name.encode() + b'\0' + path.read_bytes().replace(b'\r\n', b'\n'))
    return checksum.hexdigest()[:16]


def instance_id(data_dir):
    return sha256(str(Path(data_dir).resolve()).encode()).hexdigest()[:16]
