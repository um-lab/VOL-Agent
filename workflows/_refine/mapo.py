"""Implementation contract."""
from __future__ import annotations
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from . import prompts as P
from . import parse_json
from . import numeric_scores
from . import all_improved
from . import all_worsened
_SHOT_LABEL_RE = re.compile('\\bShot\\s+\\d+\\s*:')

def _fix_shot_label_newlines(text: str) -> str:
    if not text:
        return text
    positions = [m.start() for m in _SHOT_LABEL_RE.finditer(text)]
    if len(positions) < 2:
        return text
    prefix = text[:positions[0]]
    segments = [text[positions[i]:positions[i + 1]] for i in range(len(positions) - 1)]
    segments.append(text[positions[-1]:])
    return prefix + '\n'.join((seg.rstrip() for seg in segments))

@dataclass
class _Entry:
    kind: str
    p: str
    p_star: str
    q: dict
    label: str
    embedding: list[float]

    def to_json(self) -> dict:
        return {'kind': self.kind, 'p': self.p, 'p_star': self.p_star, 'q': self.q, 'label': self.label, 'embedding': self.embedding}

    @classmethod
    def from_json(cls, d: dict) -> '_Entry':
        return cls(kind=d.get('kind', 'frame'), p=d.get('p', ''), p_star=d.get('p_star', ''), q=d.get('q', {}), label=d.get('label', 'pos'), embedding=d.get('embedding', []))

def _index_text(prompt: str, scores: dict) -> str:
    """Implementation contract."""
    return f'PROMPT: {prompt}\nSCORES: {json.dumps(numeric_scores(scores), sort_keys=True)}'

def _sample_block(entries: list[_Entry]) -> str:
    if not entries:
        return '(none)'
    parts = []
    for i, e in enumerate(entries, 1):
        parts.append(f'[{i}] Original: {e.p}\n    Refined: {e.p_star}\n    Scores: {json.dumps(numeric_scores(e.q))}')
    return '\n'.join(parts)

class MAPO:

    def __init__(self, ops, config, db_path: Path):
        self.ops = ops
        self.cfg = config
        self.db_path = Path(db_path)
        self.entries: list[_Entry] = []
        self._load()

    def _load(self) -> None:
        if not self.db_path.exists():
            return
        try:
            data = json.loads(self.db_path.read_text(encoding='utf-8'))
            self.entries = [_Entry.from_json(d) for d in data.get('entries', [])]
        except Exception:
            self.entries = []

    def _save(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path.write_text(json.dumps({'entries': [e.to_json() for e in self.entries]}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    def _embed(self, text: str) -> Optional[list[float]]:
        try:
            return self.ops.embedding(text)
        except Exception as e:
            if self.cfg.verbose:
                print(f"{'[mapo] embedding 失败，跳过检索：'}{type(e).__name__}: {str(e)[:120]}")
            return None

    def _retrieve(self, kind: str, prompt: str, scores: dict) -> tuple[list[_Entry], list[_Entry]]:
        pool = [e for e in self.entries if e.kind == kind and e.embedding]
        if not pool:
            return ([], [])
        qvec = self._embed(_index_text(prompt, scores))
        if qvec is None:
            return ([], [])
        scored = [(self.ops.cosine(qvec, e.embedding), e) for e in pool]
        pos = sorted([x for x in scored if x[1].label == 'pos'], key=lambda t: t[0], reverse=True)
        neg = sorted([x for x in scored if x[1].label == 'neg'], key=lambda t: t[0], reverse=True)
        k = self.cfg.top_k
        return ([e for _, e in pos[:k]], [e for _, e in neg[:k]])

    def _patterns(self, kind: str, pos: list[_Entry], neg: list[_Entry]) -> str:
        if not pos and (not neg):
            return '(no learned patterns yet)'
        try:
            out = self.ops.llm('You extract concise actionable prompt-refinement patterns.', P.mapo_extract_patterns(kind, _sample_block(pos), _sample_block(neg)), model=self.cfg.llm_model, max_tokens=self.cfg.llm_max_tokens)
            pats = parse_json(out).get('patterns', [])
            return '\n'.join((f'- {p}' for p in pats)) if pats else '(none)'
        except Exception as e:
            if self.cfg.verbose:
                print(f"{'[mapo] pattern 提炼失败：'}{type(e).__name__}: {str(e)[:120]}")
            return '(none)'

    def optimize_frame(self, scene: str, prompt: str, scores: dict, feedback: str) -> tuple[str, str, str]:
        """Implementation contract."""
        try:
            r = parse_json(self.ops.llm('You are a prompt failure-analysis and mode-selection agent.', P.mapo_reason_frame(scene, prompt, json.dumps(numeric_scores(scores)), feedback), model=self.cfg.llm_model, max_tokens=self.cfg.llm_max_tokens))
        except Exception as e:
            if self.cfg.verbose:
                print(f"{'[mapo] frame reason 失败：'}{type(e).__name__}: {str(e)[:120]}")
            return ('regenerate', '', prompt)
        mode = (r.get('mode') or 'regenerate').strip().lower()
        reasoning = r.get('prompt_reasoning') or ''
        edit_prompt = (r.get('edit_prompt') or '').strip()
        if mode == 'edit' and edit_prompt:
            return ('edit', edit_prompt, prompt)
        if not self.cfg.enable_mapo:
            return ('regenerate', '', prompt)
        pos, neg = self._retrieve('frame', prompt, scores)
        patterns = self._patterns('frame', pos, neg)
        try:
            refined = parse_json(self.ops.llm('You refine image prompts surgically.', P.mapo_refine_frame(scene, prompt, reasoning, patterns), model=self.cfg.llm_model, max_tokens=self.cfg.llm_max_tokens)).get('refined_prompt') or prompt
        except Exception as e:
            if self.cfg.verbose:
                print(f"{'[mapo] frame refine 失败：'}{type(e).__name__}: {str(e)[:120]}")
            refined = prompt
        return ('regenerate', '', refined.strip() or prompt)

    def optimize_video(self, scene: str, prompt: str, scores: dict, feedback: str, video_model: str='') -> str:
        """Implementation contract."""
        try:
            reasoning = parse_json(self.ops.llm('You are a video-prompt failure-analysis agent.', P.mapo_reason_video(scene, prompt, json.dumps(numeric_scores(scores)), feedback), model=self.cfg.llm_model, max_tokens=self.cfg.llm_max_tokens)).get('prompt_reasoning') or ''
        except Exception as e:
            if self.cfg.verbose:
                print(f"{'[mapo] video reason 失败：'}{type(e).__name__}: {str(e)[:120]}")
            return prompt
        patterns = '(no learned patterns yet)' if not self.cfg.enable_mapo else self._patterns('video', *self._retrieve('video', prompt, scores))
        try:
            refined = parse_json(self.ops.llm('You refine video prompts surgically.', P.mapo_refine_video(scene, prompt, reasoning, patterns, video_model=video_model), model=self.cfg.llm_model, max_tokens=self.cfg.llm_max_tokens)).get('refined_prompt') or prompt
        except Exception as e:
            if self.cfg.verbose:
                print(f"{'[mapo] video refine 失败：'}{type(e).__name__}: {str(e)[:120]}")
            refined = prompt
        return _fix_shot_label_newlines(refined.strip() or prompt)

    def record(self, kind: str, p: str, p_star: str, q_before: dict, q_after: dict) -> None:
        """Implementation contract."""
        if not self.cfg.enable_mapo:
            return
        if all_improved(q_before, q_after):
            label = 'pos'
        elif all_worsened(q_before, q_after):
            label = 'neg'
        else:
            return
        emb = self._embed(_index_text(p, q_before))
        if emb is None:
            return
        self.entries.append(_Entry(kind=kind, p=p, p_star=p_star, q=q_before, label=label, embedding=emb))
        try:
            self._save()
        except Exception as e:
            if self.cfg.verbose:
                print(f"{'[mapo] 落盘失败：'}{type(e).__name__}: {str(e)[:120]}")
        if self.cfg.verbose:
            print(f"{'[mapo] 新增 '}{label}{' 案例（'}{kind}{'），库大小='}{len(self.entries)}")
