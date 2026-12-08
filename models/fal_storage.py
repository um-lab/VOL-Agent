"""Upload local inputs to the current user's fal account."""
from __future__ import annotations
import hashlib
import os
from pathlib import Path
from urllib.parse import urlsplit

# A URL is tied to the content that was uploaded, so paid request journals can
# identify retries even when fal returns a different URL for the same file.
_IDENTITIES = {}


def media_url(value):
    value = str(value)
    if value.startswith(('https://', 'http://', 'data:')):
        return value
    path = Path(value).expanduser()
    if not path.is_file():
        raise FileNotFoundError(path)
    if not os.environ.get('FAL_KEY'):
        raise RuntimeError('Set FAL_KEY to upload local media to fal storage')
    try:
        import fal_client
    except ImportError as exc:
        raise RuntimeError('Install fal-client to upload media to fal storage') from exc
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    url = fal_client.upload_file(str(path))
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname:
        raise ValueError('fal upload returned an invalid HTTPS URL')
    _IDENTITIES[url] = 'fal-upload-sha256:' + digest.hexdigest()
    return url


def identity_for_url(url):
    return _IDENTITIES.get(url, url)
