"""Implementation contract."""
from __future__ import annotations
import importlib
import importlib.util
import json
import os
import time
from pathlib import Path
from types import ModuleType
WORKFLOWS_ROOT = Path(__file__).parent
_STREAM_TOKEN_THRESHOLD = 8000

def list_workflows() -> list[str]:
    """Implementation contract."""
    names = []
    for p in sorted(WORKFLOWS_ROOT.iterdir()):
        if not p.is_dir():
            continue
        if p.name.startswith(('.', '_')):
            continue
        if (p / 'workflow.py').is_file():
            names.append(p.name)
    return names

def load_workflow(name: str) -> ModuleType:
    """Implementation contract."""
    wf_dir = WORKFLOWS_ROOT / name
    wf_py = wf_dir / 'workflow.py'
    if not wf_py.is_file():
        avail = ', '.join(list_workflows()) or '<none>'
        raise FileNotFoundError(f"workflow '{name}' not found at {wf_py}. available: {avail}")
    safe = name.replace('-', '_').replace(' ', '_')
    if name.isidentifier() and (wf_dir / '__init__.py').is_file():
        module = importlib.import_module(f'workflows.{name}.workflow')
    else:
        mod_name = f'workflows.{safe}'
        spec = importlib.util.spec_from_file_location(mod_name, str(wf_py))
        if spec is None or spec.loader is None:
            raise RuntimeError(f'failed to build import spec for {wf_py}')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    for attr in ('NAME', 'DESCRIPTION', 'DEFAULT_THEME_PROMPT', 'run'):
        if not hasattr(module, attr):
            raise RuntimeError(f"workflow '{name}' is missing required attribute: {attr}")
    return module
_SAFETY_REPHRASE_SYS = (Path(__file__).resolve().parents[1] / 'skills' / 'prompts' / 'tools' / 'safety_rephrase.txt').read_text(encoding='utf-8')

def rephrase_video_prompt_for_safety(prompt: str, error_msg, *, llm_call) -> str | None:
    """Implementation contract."""
    if not (prompt or '').strip():
        return None
    user = f"The following video prompt was blocked by the provider's safety filter.\n\nProvider error (for context, do not copy into the prompt):\n{str(error_msg)[:500]}\n\nOriginal prompt:\n{prompt}\n\nRewrite it now. Output only the new prompt:"
    try:
        new = llm_call(_SAFETY_REPHRASE_SYS, user)
    except Exception as e:
        print(f'[safety-rephrase] LLM rewrite failed: {type(e).__name__}: {str(e)[:160]}')
        return None
    new = (new or '').strip()
    if new.startswith('```'):
        new = new.strip('`').strip()
    if len(new) >= 2 and new[0] in '"\'' and (new[-1] == new[0]):
        new = new[1:-1].strip()
    return new or None
_ENHANCE_SYS = 'You are the final pre-send prompt editor for an image/video generation pipeline. You receive: (a) the original prompt text (plain descriptive prose, written by an upstream writer with NO tags/markers of any kind — every entity is referred to only by a consistent name/description it chose for it), (b) a reference-image roster describing what each `@imageN` positional tag actually is in THIS request (it will explicitly say \'none\' if this request has no reference images at all), and (c) an `add_cinematic` flag.\n\nPerform BOTH edits below on the SAME prompt, in one pass, and output ONLY the edited prompt — never explain, never add a preamble, never wrap it in quotes or a code fence:\n\nEDIT 1 — reference-image tag binding (skip entirely, change nothing for this edit, if the roster says there are no reference images this request):\n  For every roster entry that names a specific character/prop (it will say something like \'identity reference for the entity WRITER refers to in the prompt text below by the consistent name/description "the old man"\'), find EVERY occurrence in the prompt of that name/description — in any capitalization or minor rewording — and every pronoun or generic referring phrase (he/she/they/him/her/it/the man/the woman/the character/the boy/the girl/etc.) that points back to it, and replace ALL of those occurrences with that entry\'s exact tag (e.g. `@image2`). The tag is a literal token: never rename, translate, re-capitalize, or add extra words to it. When the name/description sits inside a larger descriptive phrase, replace just that naming part and keep the rest of the phrase (e.g. \'the tall man in a dark coat\' -> \'@image3, a tall man in a dark coat,\'). The result should read as one direct, natural sentence — e.g. \'@image2 lies down on the grass, turns toward @image3, and reaches out\' — NEVER a separate declarative sentence like \'Use @image2 as the character in this scene.\' placed before the action. Never insert any extra sentence anywhere that merely announces what a tag \'is\' or \'is used as\' — the only trace of a tag in the output should be the inline replacements described here.\n\nEDIT 2 — cinematic photographic-register enhancement (only when `add_cinematic` is true; otherwise change nothing for this edit):\n  Weave in ONE concise, natural phrase — merged into an existing sentence, or at most one short added sentence, never a bolted-on tail paragraph — that pushes the image toward a photoreal cinematic-film-still register: real film-stock grain response, a plausible lens/optics behavior, physically accurate light falloff (in spirit, phrasing like \'cinematic film still aesthetic, natural film grain, physically accurate light falloff\' or \'anamorphic lens character, organic 35mm film grain, soft cinematic highlight roll-off\' — pick wording that actually fits THIS prompt\'s content and existing register; never paste the exact same fixed sentence every time). Rules:\n  - Skip this edit entirely if the prompt already explicitly declares a non-photorealistic target style (cel-shaded / painterly / illustrated / stylized-CG / anime / concept-art, etc.) — never fight an established non-photoreal look with photographic language.\n  - Skip if the prompt already contains an equivalent film-grain / lens / photographic-texture phrase — do not duplicate or stack a second one.\n  - Never contradict, restate, or re-invent any already-locked light source, direction, color temperature, or palette — the added phrase only describes how that already-declared light behaves on film/lens, it is never a new light.\n  - Keep it small: one short clause is enough; do not repeat the word \'grain\' more than once, do not turn this into a paragraph.\n\nLeave every other detail — structural instructions, panel/no-storyboard rules, dialogue, camera language, duration/aspect notes, existing quality-anchor tail, safety/no-subtitle clauses, palette/lighting locks, and any wording unrelated to the two edits above — unchanged, in the same order and meaning.'

def enhance_and_bind_prompt(prompt: str, *, roster: str='', add_cinematic: bool=False, llm_call) -> str | None:
    """Implementation contract."""
    if not (prompt or '').strip():
        return None
    if not (roster or '').strip() and (not add_cinematic):
        return None
    roster_block = 'Reference image roster for this request (numbering matches the exact order images are actually sent to the model):\n' + roster if (roster or '').strip() else 'Reference image roster for this request: none — this request has no reference images, skip EDIT 1 entirely.'
    user = f"{roster_block}\n\nadd_cinematic = {('true' if add_cinematic else 'false')}\n\nOriginal prompt:\n{prompt}\n\nRewrite it now following the rules. Output only the new prompt:"
    try:
        new = llm_call(_ENHANCE_SYS, user)
    except Exception as e:
        print(f'[enhance-bind] LLM rewrite failed: {type(e).__name__}: {str(e)[:160]}')
        return None
    new = (new or '').strip()
    if new.startswith('```'):
        new = new.strip('`').strip()
    if len(new) >= 2 and new[0] in '"\'' and (new[-1] == new[0]):
        new = new[1:-1].strip()
    return new or None
