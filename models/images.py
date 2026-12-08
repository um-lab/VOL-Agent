from __future__ import annotations
import os
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Callable
import token_tracker as ct

IMAGE_MODEL = 'gpt-image-2'
VIDEO_MODEL = 'minimax-h3'
VLM_MODEL = 'gpt-6.1-sol'
VLM_MULTI_VIDEO_MODEL = 'gemini-3.7-flash'

def parse_prompt_file(path: Path) -> dict:
    from models.storage import SECTION_RE as _local_SECTION_RE
    text = path.read_text(encoding='utf-8')
    parts = {}
    matches = list(_local_SECTION_RE.finditer(text))
    for i, m in enumerate(matches):
        name = m.group(1).strip().upper()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        if name.startswith('IMAGE PROMPT') or name == 'IMAGE':
            parts['IMAGE'] = body
        elif name.startswith('VIDEO PROMPT') or name == 'VIDEO':
            parts['VIDEO'] = body
        elif name.startswith('SEGMENT META'):
            parts['META'] = body
        elif name.startswith('FIRST FRAME'):
            parts['FIRST'] = body
        else:
            parts[name] = body
    return parts

class ImageProviderCapabilityUnverified(RuntimeError):
    """Requested image channel/model lacks a verified generation interface."""

def gen_image(prompt, model=None, size='2K', aspect_ratio='16:9', reference_image_paths=None,
              memory_reference_image_paths=None, location_reference_image_paths=None,
              style_reference_image_paths=None, quality='medium', provider=None, on_final_prompt=None,
              channel=None, binding=None):
    from models.client import image
    return image(prompt, model=model, provider=provider, channel=channel, binding=binding,
                 size=size, aspect_ratio=aspect_ratio, reference_image_paths=reference_image_paths,
                 memory_reference_image_paths=memory_reference_image_paths,
                 location_reference_image_paths=location_reference_image_paths,
                 style_reference_image_paths=style_reference_image_paths, quality=quality,
                 on_final_prompt=on_final_prompt)
