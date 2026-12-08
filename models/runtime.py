from __future__ import annotations
import contextlib
import datetime
import json
import os
import re
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any
from typing import Callable
from typing import Iterator
from typing import Optional
from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
_PROJECT_ROOT = _paths_PROJECT_ROOT
LLMFn = Callable[..., str]
VLMFn = Callable[..., str]

def _ensure_root_on_path() -> None:
    if str(_PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(_PROJECT_ROOT))
_LOG_LOCK = threading.Lock()
_LOG_SEQ = 0
_LOG_MD_LOCK = threading.Lock()
_LOG_MD_SEQ = 0

def _log_md_path() -> Optional[Path]:
    raw = os.environ.get('VOL_LLM_LOG_DIR', '').strip()
    if not raw:
        return None
    d = Path(raw)
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return d / 'log.md'

def _run_dir_for_prompts(ctx: Any=None) -> Optional[Path]:
    fs = getattr(ctx, 'film_state', None) if ctx is not None else None
    run_dir = getattr(fs, 'run_dir', None) if fs is not None else None
    if run_dir:
        return Path(run_dir)
    raw = os.environ.get('VOL_LLM_LOG_DIR', '').strip()
    return Path(raw) if raw else None

def save_generation_prompt(kind: str, out_path, prompt: str, *, ctx: Any=None, name: str | None=None) -> Optional[Path]:
    text = (prompt or '').strip()
    if not text or not out_path:
        return None
    run_dir = _run_dir_for_prompts(ctx)
    if run_dir is None:
        return None
    stem = name or Path(str(out_path)).stem or 'unnamed'
    stem = re.sub('[^0-9A-Za-z._-]+', '_', stem).strip('._') or 'unnamed'
    kind_key = 'image' if str(kind).lower().startswith('image') else 'video'
    dest = run_dir / 'prompts' / f'{kind_key}_{stem}.txt'
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text + ('\n' if not text.endswith('\n') else ''), encoding='utf-8')
    except OSError:
        return None
    return dest

def append_call_log_md(kind: str, *, model: str='', images: Optional[list]=None, videos: Optional[list]=None, prompt: str='', output: str='', note: str='', extra: Optional[dict]=None, error: Optional[str]=None) -> None:
    d = _log_md_path()
    if d is None:
        return
    global _LOG_MD_SEQ
    with _LOG_MD_LOCK:
        _LOG_MD_SEQ += 1
        seq = _LOG_MD_SEQ
    ts = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    ctx_fields = _current_call_ctx()
    merged: dict[str, Any] = dict(ctx_fields)
    if extra:
        merged.update(extra)
    role = merged.pop('role', None)
    node_id = merged.pop('node_id', None) or merged.pop('shot_id', None)
    header = f'## #{seq:04d}  [{ts}]  `{kind}`'
    if model:
        header += f'  model=`{model}`'
    if role:
        header += f'  role=`{role}`'
    if node_id:
        header += f'  node=`{node_id}`'
    lines = [header]
    if note:
        lines.append(f'- note: {note}')
    if error:
        last_line = [ln for ln in error.strip().splitlines() if ln.strip()]
        lines.append(f'- **ERROR**: {(last_line[-1] if last_line else error)}')
    _MAX_TEXT = 8000

    def _fmt_block(label: str, text: str) -> None:
        t = (text or '').strip()
        if not t:
            return
        truncated = len(t) > _MAX_TEXT
        if truncated:
            t = t[:_MAX_TEXT] + f"{'\n...[截断，完整全文共 '}{len(text)}{' 字，见 llm_calls/ 下同序号的 txt/jsonl]'}"
        fence = '````'
        lines.append(f"- {label}（{len(text)}{' 字符）：\n'}{fence}\n{t}\n{fence}")
    _fmt_block('prompt', prompt)
    _fmt_block('output', output)

    def _one_path_line(label: Optional[str], p: Any) -> str:
        p_str = str(p) if p else ''
        exists = bool(p_str) and Path(p_str).exists()
        mark = '' if exists else '  ⚠️ NOT FOUND'
        tag = f'{label}: ' if label else ''
        return f"  - {tag}`{p_str or '(empty)'}`{mark}"

    def _fmt_group(label: str, items: Optional[list]) -> None:
        if items is None:
            return
        if not items:
            lines.append(f'- {label}: (none)')
            return
        lines.append(f'- {label}:')
        for it in items:
            if isinstance(it, (tuple, list)) and len(it) == 2:
                lines.append(_one_path_line(str(it[0]), it[1]))
            else:
                lines.append(_one_path_line(None, it))
    _fmt_group('images', images)
    _fmt_group('videos', videos)
    for k, v in merged.items():
        if v is None:
            continue
        lines.append(f'- {k}: `{v}`')
    lines.append('')
    try:
        with d.open('a', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n\n')
    except OSError:
        pass
_CALL_CTX = threading.local()

def _ctx_stack() -> list:
    st = getattr(_CALL_CTX, 'stack', None)
    if st is None:
        st = []
        _CALL_CTX.stack = st
    return st

def _current_call_ctx() -> dict:
    merged: dict[str, Any] = {}
    for frame in _ctx_stack():
        for k, v in frame.items():
            if v is not None:
                merged[k] = v
    return merged

@contextlib.contextmanager
def llm_call_context(*, role: Optional[str]=None, tools: Optional[list]=None, skills: Optional[list]=None, **extra: Any) -> Iterator[None]:
    frame: dict[str, Any] = {}
    if role is not None:
        frame['role'] = role
    if tools is not None:
        frame['tools'] = list(tools)
    if skills is not None:
        frame['skills'] = list(skills)
    for k, v in extra.items():
        if v is not None:
            frame[k] = v
    st = _ctx_stack()
    st.append(frame)
    try:
        yield
    finally:
        if st:
            st.pop()

def set_llm_log_dir(path: Optional[str | Path]) -> None:
    if path:
        os.environ['VOL_LLM_LOG_DIR'] = str(path)
    else:
        os.environ.pop('VOL_LLM_LOG_DIR', None)

def _log_dir() -> Optional[Path]:
    raw = os.environ.get('VOL_LLM_LOG_DIR', '').strip()
    if not raw:
        return None
    d = Path(raw) / 'llm_calls'
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return d

def _echo_on() -> bool:
    return os.environ.get('VOL_LLM_LOG_ECHO', '').strip() not in ('', '0', 'false', 'False')

def _short(s: str, n: int=8000) -> str:
    s = s or ''
    return s if len(s) <= n else s[:n] + f'\n…(+{len(s) - n} chars)'

def _record_call(kind: str, *, model: str, system_prompt: str, user_prompt: str, output: str, error: Optional[str], elapsed: float, extra: Optional[dict]=None) -> None:
    d = _log_dir()
    global _LOG_SEQ
    with _LOG_LOCK:
        if d is not None:
            existing = [int(p.name.split('_', 1)[0]) for p in d.glob('[0-9]*_*.txt') if p.name.split('_', 1)[0].isdigit()]
            _LOG_SEQ = max(_LOG_SEQ, max(existing, default=0))
        _LOG_SEQ += 1
        seq = _LOG_SEQ
    ts = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    safe_model = re.sub('[^0-9A-Za-z._-]+', '-', model or 'unknown')
    ctx_fields = _current_call_ctx()
    merged_extra: dict = dict(ctx_fields)
    if extra:
        merged_extra.update(extra)
    role = merged_extra.get('role')
    try:
        _md_extra = {k: v for k, v in merged_extra.items() if k != 'images'}
        append_call_log_md(kind, model=model, images=merged_extra.get('images'), prompt=user_prompt, output=output, error=error, extra=_md_extra)
    except Exception:
        pass
    if _echo_on():
        print(f"\n[vol][llm-log] #{seq:04d} {kind} model={model} role={role or '-'} ({elapsed:.2f}s{(', ERROR' if error else '')})")
        print(f'[vol][llm-log]   system: {_short(system_prompt, 400)!r}')
        print(f'[vol][llm-log]   user  : {_short(user_prompt, 400)!r}')
        print(f'[vol][llm-log]   output: {_short(error or output, 400)!r}')
    if d is None:
        return

    def _fmt_val(v: Any) -> str:
        if isinstance(v, (list, tuple)):
            return ', '.join((str(x) for x in v)) if v else '(none)'
        return str(v)
    try:
        txt = f"# seq        : {seq:04d}\n# time       : {ts}\n# kind       : {kind}\n# model      : {model}\n# elapsed_sec: {elapsed:.3f}\n# error      : {error or '(none)'}\n"
        ordered_keys = [k for k in ('role', 'tools', 'skills') if k in merged_extra] + sorted((k for k in merged_extra if k not in ('role', 'tools', 'skills')))
        for k in ordered_keys:
            txt += f'# {k:<11}: {_fmt_val(merged_extra[k])}\n'
        txt += '\n===== SYSTEM PROMPT =====\n' + (system_prompt or '') + '\n\n===== USER PROMPT =====\n' + (user_prompt or '') + '\n\n===== OUTPUT =====\n' + (output or '')
        (d / f'{seq:04d}_{kind}_{safe_model}.txt').write_text(txt, encoding='utf-8')
        rec = {'seq': seq, 'time': ts, 'kind': kind, 'model': model, 'elapsed_sec': round(elapsed, 3), 'error': error, 'role': merged_extra.get('role'), 'tools': merged_extra.get('tools'), 'skills': merged_extra.get('skills'), 'system_prompt': system_prompt, 'user_prompt': user_prompt, 'output': output}
        for k, v in merged_extra.items():
            if k not in rec:
                rec[k] = v
        with (d / 'llm_calls.jsonl').open('a', encoding='utf-8') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')
    except OSError:
        pass
_WHITEBOX_CODE_DEFAULT_MODEL = 'gpt-6.1-sol'



def whitebox_code_model(default: str) -> str:
    """Model for Blender source authoring, isolated from reviews and other calls."""
    return os.environ.get('VOL_WHITEBOX_CODE_MODEL', _WHITEBOX_CODE_DEFAULT_MODEL) or default

def _escape_raw_control_chars_in_strings(s: str) -> str:
    out = []
    in_string = False
    escape = False
    for ch in s:
        if in_string:
            if escape:
                out.append(ch)
                escape = False
                continue
            if ch == '\\':
                out.append(ch)
                escape = True
                continue
            if ch == '"':
                out.append(ch)
                in_string = False
                continue
            cp = ord(ch)
            if cp < 32:
                if ch == '\n':
                    out.append('\\n')
                elif ch == '\r':
                    out.append('\\r')
                elif ch == '\t':
                    out.append('\\t')
                else:
                    out.append(f'\\u{cp:04x}')
                continue
            out.append(ch)
        else:
            if ch == '"':
                in_string = True
            out.append(ch)
    return ''.join(out)

def _escape_bare_inner_quotes(s: str) -> str:
    out = []
    in_string = False
    escape = False
    i = 0
    n = len(s)
    _structural = {',', '}', ']', ':'}
    while i < n:
        ch = s[i]
        if not in_string:
            out.append(ch)
            if ch == '"':
                in_string = True
            i += 1
            continue
        if escape:
            out.append(ch)
            escape = False
            i += 1
            continue
        if ch == '\\':
            out.append(ch)
            escape = True
            i += 1
            continue
        if ch == '"':
            j = i + 1
            while j < n and s[j] in ' \t\r\n':
                j += 1
            nxt = s[j] if j < n else ''
            if nxt == '' or nxt in _structural:
                out.append(ch)
                in_string = False
            else:
                out.append('\\"')
            i += 1
            continue
        out.append(ch)
        i += 1
    return ''.join(out)

def parse_json(text: str) -> dict:
    s = (text or '').strip()
    fence = re.match('^```(?:json)?\\s*\\n(.*?)\\n```\\s*$', s, re.DOTALL)
    if fence:
        s = fence.group(1).strip()
    candidates = [s]
    lo, hi = (s.find('{'), s.rfind('}'))
    if lo != -1 and hi != -1 and (hi > lo):
        candidates.append(s[lo:hi + 1])
    decoder = json.JSONDecoder()
    last_err: Optional[json.JSONDecodeError] = None
    for cand in candidates:
        ctrl = _escape_raw_control_chars_in_strings(cand)
        variants = (cand, ctrl, _escape_bare_inner_quotes(cand), _escape_bare_inner_quotes(ctrl))
        for variant in variants:
            try:
                return json.loads(variant)
            except json.JSONDecodeError as e:
                last_err = e
            start = variant.find('{')
            if start != -1:
                try:
                    obj, _end = decoder.raw_decode(variant[start:])
                    if isinstance(obj, dict):
                        return obj
                except json.JSONDecodeError as e:
                    last_err = e
                    try:
                        prefix = variant[start:start + e.pos]
                        obj2, _end2 = decoder.raw_decode(prefix + '}')
                        if isinstance(obj2, dict):
                            return obj2
                    except (json.JSONDecodeError, ValueError):
                        pass
    if last_err is not None:
        preview = candidates[-1][:300]
        raise ValueError(f'model output is not valid JSON ({last_err}); first 300 chars: {preview}')
    raise ValueError(f'no JSON object found in model output: {s[:300]}')


def default_llm(system_prompt, user_prompt, *, model=None, max_tokens=4000, provider=None, channel=None, binding=None, **kwargs):
    from models.client import text
    return text(user_prompt, system_prompt=system_prompt, model=model, max_tokens=max_tokens,
                channel=channel or provider, binding=binding, **kwargs)


def default_vlm(prompt, images=None, *, system_prompt=None, model=None, videos=None,
                max_tokens=2048, temperature=0.3, provider=None, channel=None, binding=None, **kwargs):
    from models.client import vision
    return vision(prompt, images=images, videos=videos, system_prompt=system_prompt,
                  model=model, max_tokens=max_tokens, temperature=temperature,
                  channel=channel or provider, binding=binding, **kwargs)
