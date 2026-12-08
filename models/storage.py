"""Local helpers for media input and output."""
import hashlib
import re
from pathlib import Path

def _calculate_sha1(local_path: Path) -> str:
    digest = hashlib.sha1()
    with Path(local_path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(65536), b''):
            digest.update(chunk)
    return digest.hexdigest()

SECTION_RE = re.compile(r'^==\s*([A-Z][A-Z0-9 _/\-]*?[A-Z0-9])\b[^\n]*?==\s*$', re.MULTILINE)
