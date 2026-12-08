"""Implementation contract."""
from __future__ import annotations
import json
import re
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Callable
from typing import Optional

def _escape_raw_control_chars_in_strings(s: str) -> str:
    """Implementation contract."""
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

def parse_json(text: str) -> dict:
    s = (text or '').strip()
    fence = re.search('```(?:json)?\\s*\\n?(.*?)\\n?```', s, re.DOTALL)
    if fence:
        s = fence.group(1).strip()
    candidates = [s]
    lo, hi = (s.find('{'), s.rfind('}'))
    if lo != -1 and hi != -1 and (hi > lo):
        candidates.append(s[lo:hi + 1])
    for cand in candidates:
        for variant in (cand, _escape_raw_control_chars_in_strings(cand)):
            try:
                return json.loads(variant)
            except json.JSONDecodeError:
                continue
    raise ValueError(f'no JSON object found in model output: {s[:300]}')

def numeric_scores(q: dict) -> dict[str, float]:
    """Implementation contract."""
    out: dict[str, float] = {}
    for k, v in (q or {}).items():
        if k in ('reasoning',):
            continue
        if isinstance(v, (int, float)):
            out[k] = float(v)
        elif isinstance(v, str):
            try:
                out[k] = float(v.strip())
            except ValueError:
                continue
    return out

def aggregate(q: dict) -> float:
    """Implementation contract."""
    vals = list(numeric_scores(q).values())
    return sum(vals) / len(vals) if vals else 0.0

def all_improved(before: dict, after: dict) -> bool:
    b, a = (numeric_scores(before), numeric_scores(after))
    keys = set(b) & set(a)
    return bool(keys) and all((a[k] > b[k] for k in keys))

def all_worsened(before: dict, after: dict) -> bool:
    b, a = (numeric_scores(before), numeric_scores(after))
    keys = set(b) & set(a)
    return bool(keys) and all((a[k] < b[k] for k in keys))

@dataclass
class SegmentTriplet:
    """Implementation contract."""
    video: Path
    begin_frame: Path
    end_frame: Optional[Path] = None

@dataclass
class SegmentContext:
    """Implementation contract."""
    scene_description: str
    video_prompt: str
    begin_frame_prompt: str = ''
    end_frame_prompt: str = ''
    reference_images: list[Path] = field(default_factory=list)
    relevant_scenes_text: str = ''
    prior_states_text: str = ''
    prev_video: Optional[Path] = None
    prev_scene_description: str = ''
    prev_states_text: str = ''
    image_model: str = 'gpt-image-2'
    video_model: str = 'veo-3.1-generate-001'
    duration: int = 6
    ratio: str = '16:9'
    resolution: str = '720p'
    seg_id: str = 'seg'
    external_feedback: str = ''

@dataclass
class RefineResult:
    video: Path
    begin_frame: Path
    end_frame: Optional[Path]
    video_prompt: str
    frame_states: dict = field(default_factory=dict)
    video_states: dict = field(default_factory=dict)
    frame_scores: dict = field(default_factory=dict)
    video_scores: dict = field(default_factory=dict)
    n_frame_candidates: int = 1
    n_video_candidates: int = 1
    changed: bool = False

@dataclass
class RefineConfig:
    frame_iters: int = 2
    video_iters: int = 2
    batch: int = 1
    early_stop: float = 9.0
    top_k: int = 3
    max_frame_candidates: int = 6
    max_video_candidates: int = 6
    enable_mapo: bool = True
    enable_video_understanding: bool = True
    improve_begin_frame: bool = False
    vlm_model: Optional[str] = None
    llm_model: str = 'claude-sonnet-4.5'
    llm_max_tokens: int = 4000
    verbose: bool = True

@dataclass
class RefineOps:
    vlm: Callable
    vlm_video: Callable
    embedding: Callable
    cosine: Callable
    llm: Callable
    gen_image: Callable
    gen_video: Callable
    download: Callable
    extract_last_frame: Callable
    extract_frames: Callable
    resize_image_to: Callable
    resolution_to_wh: Callable
    is_content_blocked: Callable

    @classmethod
    def default(cls) -> 'RefineOps':
        import video_api as va
        from models.types import _is_content_blocked_error
        from models.client import text

        def _llm(system_prompt: str, user_prompt: str, *, model: str, max_tokens: int) -> str:
            return text(user_prompt, system_prompt=system_prompt, model=model, max_tokens=max_tokens)
        return cls(vlm=va.call_vlm, vlm_video=va.call_vlm_video, embedding=va.call_embedding, cosine=va.cosine_similarity, llm=_llm, gen_image=va.gen_image, gen_video=va.gen_video, download=va.download, extract_last_frame=va.extract_last_frame, extract_frames=va.extract_frames, resize_image_to=va.resize_image_to, resolution_to_wh=va.resolution_to_wh, is_content_blocked=_is_content_blocked_error)

from .engine import RefineEngine
__all__ = ['parse_json', 'numeric_scores', 'aggregate', 'all_improved', 'all_worsened', 'SegmentTriplet', 'SegmentContext', 'RefineResult', 'RefineConfig', 'RefineOps', 'RefineEngine']
