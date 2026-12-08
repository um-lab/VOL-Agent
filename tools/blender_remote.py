"""Remote Blender bridge with verified file staging; no shared disk or SSH needed.

The installed add-on's NUL-delimited execute protocol is the only network
dependency. Scripts and files use compressed, bounded messages so its timer
based receiver can process them. All workflow-facing paths remain local.
"""
from __future__ import annotations
import ast
import base64
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import os
from pathlib import Path
from pathlib import PureWindowsPath
import platform
import tempfile
import uuid
import zlib
_endpoint = ContextVar('vol_blender_endpoint', default=(None, None))
LOCAL_HOSTS = {'127.0.0.1', 'localhost', '::1'}
UPLOAD_CHUNK = 24 * 1024
DOWNLOAD_CHUNK = 192 * 1024

def endpoint(host=None, port=None):
    configured_host, configured_port = _endpoint.get()
    host = str(host or configured_host or os.environ.get('VOL_BLENDER_MCP_HOST') or '127.0.0.1').strip()
    selected = port if port is not None else configured_port if not host or host == configured_host else None
    if selected is None:
        selected = os.environ.get('VOL_BLENDER_MCP_PORT') or (9876 if host in LOCAL_HOSTS else 19000)
    port = int(selected)
    if not host or not 1 <= port <= 65535:
        raise ValueError('Invalid Blender MCP host or port')
    return (host, port)

def configure_endpoint(host=None, port=None):
    return _endpoint.set(endpoint(host, port))

def reset_endpoint(token):
    _endpoint.reset(token)

@contextmanager
def endpoint_context(host=None, port=None):
    token = configure_endpoint(host, port)
    try:
        yield endpoint()
    finally:
        reset_endpoint(token)

def _hash(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()

def _absolute(value):
    return isinstance(value, str) and (value.startswith('/') or PureWindowsPath(value).is_absolute())

def _existing_path(value):
    if not isinstance(value, str) or not value or value in {'/', '\\', '.', '..'}:
        return False
    try:
        return Path(value).exists()
    except (OSError, ValueError):
        return False

class RemoteBlender:

    def __init__(self, host=None, port=None):
        self.host, self.port = endpoint(host, port)
        self.remote = self.host not in LOCAL_HOSTS or os.environ.get('VOL_BLENDER_REMOTE_FILES') == '1'
        self._root_path = None

    def call(self, code, timeout=180):
        from tools.blender_render import execute_blender_mcp
        return execute_blender_mcp(code, host=self.host, port=self.port, timeout=timeout)

    @property
    def root(self):
        if self._root_path is None:
            identity = hashlib.sha256((platform.node() + '\n' + str(Path.cwd().resolve())).encode()).hexdigest()[:20]
            record = self.call(f"from pathlib import Path\nimport tempfile\np = Path(tempfile.gettempdir()) / 'vol-agent' / {identity!r}\np.mkdir(parents=True, exist_ok=True)\nresult = {{'path': str(p)}}")
            self._root_path = record['path']
        return self._root_path

    def remote_path(self, path):
        raw = str(Path(path).absolute())
        parts = [part.replace(':', '_') for part in raw.replace('\\', '/').split('/') if part]
        separator = '\\' if PureWindowsPath(self.root).drive else '/'
        return self.root + separator + separator.join(['files', *parts])

    def upload(self, local_path):
        local = Path(local_path).absolute()
        if not local.is_file():
            raise FileNotFoundError(f'Blender input file missing: {local}')
        target = self.remote_path(local)
        digest, size = (_hash(local), local.stat().st_size)
        existing = self.call(f"from pathlib import Path\nimport hashlib\np = Path({target!r})\ndigest = None\nif p.is_file():\n    with p.open('rb') as f:\n        digest = hashlib.file_digest(f, 'sha256').hexdigest()\nresult = {{'sha256': digest}}\n")
        if existing['sha256'] == digest:
            return target
        stage = target + '.upload-' + uuid.uuid4().hex
        self.call('from pathlib import Path\n' + f"p = Path({stage!r})\np.parent.mkdir(parents=True, exist_ok=True)\np.write_bytes(b'')\nresult = {{}}")
        compressor = zlib.compressobj(level=6)
        pending = b''
        with local.open('rb') as stream:
            while True:
                block = stream.read(1024 * 1024)
                pending += compressor.compress(block) if block else compressor.flush()
                while len(pending) >= UPLOAD_CHUNK or (not block and pending):
                    chunk, pending = (pending[:UPLOAD_CHUNK], pending[UPLOAD_CHUNK:])
                    encoded = base64.b64encode(chunk).decode('ascii')
                    self.call('import base64\n' + f"with open({stage!r}, 'ab') as f:\n    f.write(base64.b64decode({encoded!r}))\nresult = {{}}")
                if not block:
                    break
        self.call(f"from pathlib import Path\nimport hashlib, zlib\nstage, target = Path({stage!r}), Path({target!r})\nready = stage.with_suffix(stage.suffix + '.ready')\ndecoder = zlib.decompressobj()\nwith stage.open('rb') as src, ready.open('wb') as dst:\n    for block in iter(lambda: src.read(1048576), b''):\n        dst.write(decoder.decompress(block))\n    dst.write(decoder.flush())\nwith ready.open('rb') as f:\n    digest = hashlib.file_digest(f, 'sha256').hexdigest()\nif not decoder.eof or digest != {digest!r} or ready.stat().st_size != {size}:\n    ready.unlink(missing_ok=True)\n    raise ValueError('Blender upload checksum mismatch')\nready.replace(target)\nstage.unlink()\nresult = {{'sha256': digest}}")
        return target

    def download(self, remote_path, local_path):
        local = Path(local_path).absolute()
        record = self.call(f"from pathlib import Path\nimport hashlib\np = Path({str(remote_path)!r})\nwith p.open('rb') as f:\n    digest = hashlib.file_digest(f, 'sha256').hexdigest()\nresult = {{'size': p.stat().st_size, 'sha256': digest}}")
        if local.is_file() and local.stat().st_size == record['size'] and (_hash(local) == record['sha256']):
            return local
        local.parent.mkdir(parents=True, exist_ok=True)
        fd, staged = tempfile.mkstemp(prefix=local.name + '.download-', dir=local.parent)
        try:
            with os.fdopen(fd, 'wb') as out:
                for offset in range(0, record['size'], DOWNLOAD_CHUNK):
                    response = self.call(f"import base64, zlib\nwith open({str(remote_path)!r}, 'rb') as f:\n    f.seek({offset})\n    chunk = f.read({DOWNLOAD_CHUNK})\nresult = {{'data': base64.b64encode(zlib.compress(chunk)).decode('ascii')}}")
                    chunk = zlib.decompress(base64.b64decode(response['data'], validate=True))
                    if len(chunk) != min(DOWNLOAD_CHUNK, record['size'] - offset):
                        raise RuntimeError('Blender download returned a truncated chunk')
                    out.write(chunk)
            if Path(staged).stat().st_size != record['size'] or _hash(staged) != record['sha256']:
                raise RuntimeError('Blender download checksum mismatch')
            os.replace(staged, local)
            return local
        finally:
            Path(staged).unlink(missing_ok=True)

    def execute_script(self, code, timeout=180):
        with tempfile.TemporaryDirectory(prefix='vol_remote_script_') as directory:
            script = Path(directory) / 'request.py'
            script.write_text(code, encoding='utf-8')
            remote_script = self.upload(script)
        try:
            return self.call('from pathlib import Path\n' + f"_vol_script = Path({remote_script!r})\nexec(compile(_vol_script.read_text(encoding='utf-8'), str(_vol_script), 'exec'), globals())", timeout=timeout)
        finally:
            try:
                self.call(f'from pathlib import Path\nPath({remote_script!r}).unlink(missing_ok=True)\nresult = {{}}')
            except Exception:
                pass

class _Paths:

    def __init__(self, client):
        self.client, self.mapping = (client, {})
        self.directories = set()

    def path(self, value):
        if value not in self.mapping:
            self.mapping[value] = self.client.remote_path(value)
        return self.mapping[value]

    def code(self, value):
        paths = self

        class Literals(ast.NodeTransformer):

            def visit_Constant(self, node):
                if isinstance(node.value, str) and node.value not in {'/', '\\'} and (_absolute(node.value) or _existing_path(node.value)):
                    return ast.copy_location(ast.Constant(paths.path(node.value)), node)
                return node
        return ast.unparse(Literals().visit(ast.parse(value)))

    def translate(self, value, key=None):
        if isinstance(value, dict):
            return {k: self.translate(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [self.translate(v) for v in value]
        if isinstance(value, tuple):
            return tuple((self.translate(v) for v in value))
        if isinstance(value, str):
            if key in {'python', 'scene_python', 'shot_python'}:
                return self.code(value)
            path_keys = {'source', 'checkpoint', 'path', 'blend_path', 'state_path', 'state_blend_path', 'output_dir', 'work_dir', 'manifest_path', 'reference_image', 'anchor_image'}
            if value and (_absolute(value) or (key in path_keys and '://' not in value)):
                translated = self.path(value)
                if key in {'output_dir', 'work_dir'}:
                    self.directories.add(translated)
                return translated
        return value

    def prepare(self):
        for local in self.mapping:
            if Path(local).is_file():
                self.client.upload(local)
        directories = {str(PureWindowsPath(p).parent) if PureWindowsPath(p).drive else str(Path(p).parent) for p in self.mapping.values()}
        directories.update((remote for local, remote in self.mapping.items() if Path(local).is_dir()))
        directories.update(self.directories)
        directories = sorted(directories)
        self.client.call('from pathlib import Path\n' + f'for p in {directories!r}:\n    Path(p).mkdir(parents=True, exist_ok=True)\nresult = {{}}')

    def restore(self, value):
        reverse = {v: k for k, v in self.mapping.items()}
        if isinstance(value, dict):
            return {k: self.restore(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.restore(v) for v in value]
        if isinstance(value, str):
            if value in reverse:
                return reverse[value]
            for remote, local in sorted(reverse.items(), key=lambda p: len(p[0]), reverse=True):
                value = value.replace(remote, local)
        return value

def invoke_remote(request, runtime, *, port=None, host=None):
    client = RemoteBlender(host, port)
    paths = _Paths(client)
    translated = paths.translate(request)
    if request.get('source') and (not Path(request['source']).is_file()):
        raise FileNotFoundError(request['source'])
    assets = request.get('assets', {})
    for asset in assets.values() if isinstance(assets, dict) else assets:
        if not Path(asset['blend_path']).is_file():
            raise FileNotFoundError(asset['blend_path'])
    paths.prepare()
    result = client.execute_script('VOL_REQUEST = ' + repr(translated) + '\n' + Path(runtime).read_text(), timeout=180)
    outputs = []
    op = request['op']
    if op in {'load', 'execute', 'normalize_entity', 'append_entities'} and (not result.get('error')):
        outputs.append(request['checkpoint'])
    if op in {'save_base', 'save_entity', 'preview', 'preview_entity'} and (not result.get('error')):
        outputs.append(request['path'])
    if op == 'export' and (not result.get('error')):
        outputs.extend([request['blend_path'], request['state_path']])
    for local in outputs:
        client.download(paths.path(local), local)
    return paths.restore(result)

def execute_remote_program(code, output_paths, *, port=None, host=None):
    """Stage the checked-in legacy generators and return local file products."""
    client = RemoteBlender(host, port)
    paths = _Paths(client)
    translated = paths.code(code)
    for path in output_paths:
        paths.path(str(path))
    paths.prepare()
    result = client.execute_script(translated)
    for local in output_paths:
        client.download(paths.path(str(local)), local)
    return paths.restore(result)
