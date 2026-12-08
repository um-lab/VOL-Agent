from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

def write_text_atomic(path: Path, content: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f'.{path.name}.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)

def write_json_atomic(path: Path, data: object) -> None:
    write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + '\n')


import json
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
FINAL_KEY = 'final'
_INDEX_FILENAME = 'index.json'
_META_FILENAME = 'meta.json'

@dataclass
class ArtifactRecord:
    key: str
    kind: str
    description: str = ''
    data_path: str = ''
    text: Optional[str] = None
    created_ts: float = 0.0

    def to_dict(self) -> dict:
        d = {'key': self.key, 'kind': self.kind, 'description': self.description, 'data_path': self.data_path, 'created_ts': self.created_ts}
        if self.text is not None:
            d['text'] = self.text
        return d

    @classmethod
    def from_dict(cls, obj: dict) -> 'artifact_store_ArtifactRecord':
        return cls(key=str(obj.get('key', '')), kind=str(obj.get('kind', '')), description=str(obj.get('description', '')), data_path=str(obj.get('data_path', '')), text=obj.get('text'), created_ts=float(obj.get('created_ts', 0.0) or 0.0))

class ArtifactStore:

    def __init__(self, scope_dir: Path):
        self.scope_dir = Path(scope_dir)
        self.artifacts_dir = self.scope_dir / '.artifacts'
        self._index_path = self.artifacts_dir / _INDEX_FILENAME
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        self._records: dict[str, ArtifactRecord] = {}
        self._load()

    def _load(self) -> None:
        if self._index_path.exists() and self._index_path.stat().st_size > 0:
            try:
                data = json.loads(self._index_path.read_text(encoding='utf-8'))
                for rec in data.get('records', []):
                    r = ArtifactRecord.from_dict(rec)
                    if r.key:
                        self._records[r.key] = r
            except (json.JSONDecodeError, OSError):
                pass
        for sub in sorted(self.artifacts_dir.iterdir() if self.artifacts_dir.exists() else []):
            if not sub.is_dir():
                continue
            meta_path = sub / _META_FILENAME
            if not meta_path.exists():
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding='utf-8'))
                r = ArtifactRecord.from_dict(meta)
                if r.key and r.key not in self._records:
                    self._records[r.key] = r
            except (json.JSONDecodeError, OSError):
                continue

    def _save_index(self) -> None:
        try:
            payload = {'records': [r.to_dict() for r in self._records.values()]}
            self._index_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        except OSError:
            pass

    def put(self, *, key: str, kind: str, description: str='', data_path: Optional[Path]=None, text: Optional[str]=None, copy_data: bool=True) -> ArtifactRecord:
        if not key:
            raise ValueError('artifact_store.put: key must not be empty')
        if not kind:
            raise ValueError('artifact_store.put: kind must not be empty')
        if data_path is None and text is None:
            raise ValueError('artifact_store.put: at least one of data_path and text is required')
        entry_dir = self.artifacts_dir / _safe_dir_name(key)
        entry_dir.mkdir(parents=True, exist_ok=True)
        stored_data_path = ''
        if data_path is not None:
            src = Path(data_path)
            if not src.exists() or src.stat().st_size == 0:
                raise ValueError(f"{'artifact_store.put: data_path does not exist or is empty: '}{src}")
            if copy_data:
                dst = entry_dir / f"data{src.suffix or '.bin'}"
                if dst.resolve() != src.resolve():
                    shutil.copy2(src, dst)
                stored_data_path = str(dst)
            else:
                stored_data_path = str(src)
        rec = ArtifactRecord(key=key, kind=kind, description=description, data_path=stored_data_path, text=text, created_ts=time.time())
        try:
            (entry_dir / _META_FILENAME).write_text(json.dumps(rec.to_dict(), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        except OSError:
            pass
        self._records[key] = rec
        self._save_index()
        return rec

    def get(self, key: str) -> Optional[ArtifactRecord]:
        return self._records.get(key)

    def has(self, key: str) -> bool:
        return key in self._records

    def list(self) -> list[ArtifactRecord]:
        return sorted(self._records.values(), key=lambda r: r.created_ts)

    def catalog_text(self) -> str:
        recs = self.list()
        if not recs:
            return '(no artifacts yet)'
        lines = []
        for r in recs:
            head = f'- key={r.key!r} kind={r.kind!r}'
            if r.data_path:
                head += f' path={r.data_path}'
            if r.description:
                head += f' — {r.description[:120]}'
            lines.append(head)
        return '\n'.join(lines)

    def final(self) -> Optional[ArtifactRecord]:
        return self._records.get(FINAL_KEY)

def _safe_dir_name(key: str) -> str:
    safe = ''.join((c if c.isalnum() or c in '._-' else '_' for c in key))
    return safe or 'unnamed'

def store_from_context(context: dict) -> ArtifactStore:
    scope = context.get('work_dir')
    if not scope:
        raise ValueError('artifact_store: context is missing work_dir (the orchestrator must allocate a scope directory)')
    return ArtifactStore(Path(scope))
