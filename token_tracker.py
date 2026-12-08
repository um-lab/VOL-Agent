"""Record provider token usage and explicitly labelled local estimates, without pricing."""
from __future__ import annotations
import atexit
import json
import math
import threading
import time
from pathlib import Path
from typing import Any
_GPT_IMAGE_QUALITY_AXIS = {'low': 16, 'medium': 48, 'high': 96}
_GPT_IMAGE_AREA_OFFSET = 2000000
_GPT_IMAGE_AREA_DENOM = 4000000
_last_raw = threading.local()

def _parse_wxh(size: str | None) -> tuple[int, int] | None:
    if not size:
        return None
    s = str(size).strip().lower()
    if 'x' not in s:
        return None
    a, b = s.split('x', 1)
    if a.strip().isdigit() and b.strip().isdigit():
        w, h = (int(a), int(b))
        if w > 0 and h > 0:
            return (w, h)
    return None

def gpt_image_output_tokens(width: int, height: int, quality: str='high') -> int:
    """Implementation contract."""
    q = _GPT_IMAGE_QUALITY_AXIS.get((quality or 'high').lower())
    if q is None:
        q = _GPT_IMAGE_QUALITY_AXIS['high']
    w, h = (int(width), int(height))
    if w <= 0 or h <= 0:
        return 0
    long_edge = max(w, h)
    short_edge = min(w, h)
    short_axis = (2 * q * short_edge + long_edge) // (2 * long_edge)
    return (q * short_axis * (_GPT_IMAGE_AREA_OFFSET + w * h) + _GPT_IMAGE_AREA_DENOM - 1) // _GPT_IMAGE_AREA_DENOM

def gpt_image_input_tokens(width: int, height: int) -> int:
    """Implementation contract."""
    patch = 32
    budget = 1536
    w, h = (max(1, int(width)), max(1, int(height)))
    long_side = max(w, h)
    scale = min(2.0, max(1.0, 1024.0 / long_side))
    ew, eh = (max(1, math.floor(w * scale)), max(1, math.floor(h * scale)))
    pw, ph = (math.ceil(ew / patch), math.ceil(eh / patch))
    cw, ch = (ew, eh)
    if pw > 3 * ph:
        ph = math.ceil(pw / 3)
        cw, ch = (pw * patch, ph * patch)
    elif ph > 3 * pw:
        pw = math.ceil(ph / 3)
        cw, ch = (pw * patch, ph * patch)
    if pw * ph <= budget:
        return pw * ph
    area_scale = math.sqrt(patch * patch * budget / (cw * ch))
    sw, sh = (cw * area_scale / patch, ch * area_scale / patch)
    if math.ceil(sw) * math.ceil(sh) <= budget:
        return max(1, math.ceil(sw)) * max(1, math.ceil(sh))
    fit = min(math.floor(sw) / sw if sw else 1.0, math.floor(sh) / sh if sh else 1.0)
    return max(1, math.ceil(sw * fit)) * max(1, math.ceil(sh * fit))

def estimate_text_tokens(text: str | None) -> int:
    """Implementation contract."""
    if not text:
        return 0
    cjk = 0
    other = 0
    for ch in text:
        o = ord(ch)
        if 19968 <= o <= 40959 or 13312 <= o <= 19903 or 63744 <= o <= 64255:
            cjk += 1
        else:
            other += 1
    return max(1, cjk + (other + 3) // 4)


def _get_last_raw_json() -> dict | None:
    """Implementation contract."""
    return getattr(_last_raw, 'json', None)




def _as_dict(value):
    if isinstance(value, dict):
        return value
    if hasattr(value, 'model_dump'):
        return value.model_dump()
    if hasattr(value, '__dict__'):
        return vars(value)
    return None

def _find_nested_usage(obj, *, depth=0):
    obj = _as_dict(obj)
    if not obj or depth > 6:
        return None
    usage = _as_dict(obj.get('usage'))
    if usage:
        return usage
    for key in ('task_info', 'output', 'result', 'data', 'response'):
        hit = _find_nested_usage(obj.get(key), depth=depth + 1)
        if hit:
            return hit
    return None

def _try_extract_usage(response, *, allow_raw_fallback=True):
    usage = _as_dict(getattr(response, 'usage', None)) or _find_nested_usage(response)
    if not usage and allow_raw_fallback:
        usage = _find_nested_usage(_get_last_raw_json())
    if not usage:
        return None

    def tokens(obj):
        return {key: tokens(value) if isinstance(value, dict) else value for key, value in obj.items() if 'tokens' in key and value is not None}
    return tokens(usage) or None
_lock = threading.RLock()
_records = []
_usage_file = None
_usage_fp = None

def init_usage_file(path):
    """Resume an append-only token ledger; switching runs isolates their totals."""
    global _usage_file, _usage_fp, _records
    target = Path(path).expanduser().resolve()
    with _lock:
        if target == _usage_file and _usage_fp is not None:
            return
        if _usage_fp is not None:
            _usage_fp.close()
        target.parent.mkdir(parents=True, exist_ok=True)
        records = []
        if target.exists():
            for line in target.read_text(encoding='utf-8').splitlines():
                if line.strip():
                    records.append(json.loads(line))
        _usage_file = target
        _records = records
        _usage_fp = target.open('a', encoding='utf-8', buffering=1)

def log_usage(model, api_type, response=None, elapsed=0.0, *, image_size=None, quality=None, input_text=None, output_text=None, ref_image_sizes=None, n=1):
    """Prefer response usage; estimates and unknown counters remain distinguishable."""
    usage = _try_extract_usage(response, allow_raw_fallback=False) if response is not None else None
    usage = usage or {}
    details = usage.get('input_tokens_details') or usage.get('prompt_tokens_details') or {}

    def count(key, alternate):
        value = usage.get(key, usage.get(alternate))
        return max(0, int(value)) if value is not None else None
    incoming = count('prompt_tokens', 'input_tokens')
    outgoing = count('completion_tokens', 'output_tokens')
    input_source = 'reported' if incoming is not None else 'unknown'
    output_source = 'reported' if outgoing is not None else 'unknown'
    if incoming is None and details:
        pieces = [details.get(k) for k in ('text_tokens', 'image_tokens', 'audio_tokens')]
        if any((v is not None for v in pieces)):
            incoming = sum((int(v or 0) for v in pieces))
            input_source = 'reported'
    if incoming is None and input_text is not None:
        incoming = estimate_text_tokens(input_text)
        if api_type == 'image' and model.startswith('gpt-image'):
            incoming += sum((gpt_image_input_tokens(w, h) for w, h in ref_image_sizes or []))
        input_source = 'estimated'
    if outgoing is None and output_text is not None:
        outgoing = estimate_text_tokens(output_text)
        output_source = 'estimated'
    if outgoing is None and api_type == 'image' and model.startswith('gpt-image'):
        width, height = _parse_wxh(image_size) or (1536, 1024)
        outgoing = gpt_image_output_tokens(width, height, quality or 'high') * max(1, int(n))
        output_source = 'estimated'
    record = {'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'model': model, 'type': api_type, 'elapsed': elapsed, 'prompt_tokens': incoming or 0, 'completion_tokens': outgoing or 0, 'input_source': input_source, 'output_source': output_source, 'total_tokens': int(usage.get('total_tokens', (incoming or 0) + (outgoing or 0))), 'usage': usage}
    with _lock:
        _records.append(record)
        if _usage_fp is not None:
            _usage_fp.write(json.dumps(record, ensure_ascii=False) + '\n')
            _usage_fp.flush()
    print(f"[tokens] {api_type}/{model} in={(incoming if incoming is not None else 'unknown')} ({input_source}) out={(outgoing if outgoing is not None else 'unknown')} ({output_source})")

def get_summary():
    with _lock:
        result = {'calls': len(_records), 'prompt_tokens': 0, 'completion_tokens': 0, 'reported_prompt_tokens': 0, 'reported_completion_tokens': 0, 'estimated_prompt_tokens': 0, 'estimated_completion_tokens': 0, 'unknown_input_calls': 0, 'unknown_output_calls': 0, 'total_tokens': 0, 'cache_read_input_tokens': 0, 'cache_creation_input_tokens': 0, 'by_type': {}}
        for row in _records:
            group = result['by_type'].setdefault(row['type'], {'count': 0, 'prompt_tokens': 0, 'completion_tokens': 0})
            group['count'] += 1
            result['total_tokens'] += row['total_tokens']
            for key in ('cache_read_input_tokens', 'cache_creation_input_tokens'):
                result[key] += int(row['usage'].get(key, 0) or 0)
            for field, direction in [('prompt_tokens', 'input'), ('completion_tokens', 'output')]:
                value = row[field]
                result[field] += value
                group[field] += value
                source = row[direction + '_source']
                if source == 'unknown':
                    result['unknown_' + direction + '_calls'] += 1
                else:
                    result[source + '_' + field] += value
        return result

def write_token_summary_json(run_dir=None):
    with _lock:
        folder = _usage_file.parent if _usage_file else Path(run_dir) if run_dir is not None else None
        if folder is None:
            return None
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / 'token_summary.json'
        staging = target.with_suffix('.tmp')
        staging.write_text(json.dumps(get_summary(), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        staging.replace(target)
        return target

def print_summary():
    summary = get_summary()
    print(f"\n[TOKEN SUMMARY] calls={summary['calls']} in={summary['prompt_tokens']} out={summary['completion_tokens']} (see reported/estimated/unknown breakdown in token_summary.json)")
    write_token_summary_json()

def _on_exit():
    if _records:
        print_summary()
    if _usage_fp is not None:
        _usage_fp.close()
atexit.register(_on_exit)
