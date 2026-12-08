"""Tool tool implementation."""
from __future__ import annotations
import hashlib
import json
import re
from pathlib import Path
import time
from typing import Optional

def _resolve_under_scope(inputs: dict, raw: str) -> Optional[Path]:
    if not (isinstance(raw, str) and raw.strip()):
        return None
    p = Path(raw.strip())
    if p.exists() and p.is_file():
        return p
    if not p.is_absolute():
        scope = inputs.get('work_dir')
        if scope:
            cand = Path(scope) / p
            if cand.exists() and cand.is_file():
                return cand
    return None

def _tool_artifact_put(inputs: dict, ctx: 'tool_ext_ToolContext'):
    from vol.artifacts import store_from_context as _artifact_store_store_from_context
    from tools.registry import _require_text as _host_require_text
    key = _host_require_text(inputs, 'key', 'artifact-put')
    kind = _host_require_text(inputs, 'kind', 'artifact-put')
    store = _artifact_store_store_from_context(inputs)
    data_path_val = inputs.get('data_path')
    text_val = inputs.get('text')
    if data_path_val is not None:
        resolved = _resolve_under_scope(inputs, str(data_path_val))
        if resolved is not None:
            data_path_val = str(resolved)
    if data_path_val is None and text_val is None:
        u = inputs.get('user_input')
        if isinstance(u, str) and u.strip():
            resolved = _resolve_under_scope(inputs, u)
            if resolved is not None:
                data_path_val = str(resolved)
            else:
                text_val = u
    rec = store.put(key=key, kind=kind, description=str(inputs.get('description', '') or ''), data_path=Path(data_path_val) if data_path_val else None, text=text_val, copy_data=bool(inputs.get('copy_data', True)))
    return rec.data_path or (rec.text or '')

def _tool_artifact_get(inputs: dict, ctx: 'tool_ext_ToolContext'):
    from vol.artifacts import store_from_context as _artifact_store_store_from_context
    from tools.registry import _require_text as _host_require_text
    key = _host_require_text(inputs, 'key', 'artifact-get')
    store = _artifact_store_store_from_context(inputs)
    rec = store.get(key)
    if rec is None:
        raise KeyError(f"{'artifact-get: key not found='}{key!r}{' ; artifacts in the current scope:\n'}{store.catalog_text()}")
    return rec.data_path or (rec.text or '')

def _tool_artifact_list(inputs: dict, ctx: 'tool_ext_ToolContext'):
    from vol.artifacts import store_from_context as _artifact_store_store_from_context
    store = _artifact_store_store_from_context(inputs)
    return store.catalog_text()
from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
