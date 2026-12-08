"""OpenRouter chat completions with image and single-video inputs."""
from __future__ import annotations
import requests
from models.fal_storage import media_url


def call(bound, prompt, options):
    if bound.kind not in ('text', 'vision'):
        raise ValueError('OpenRouter channel supports text and vision only')
    images = options.get('images') or []
    videos = options.get('videos') or []
    captions = options.get('image_captions') or []
    video_captions = options.get('video_captions') or []
    parts = [{'type': 'text', 'text': prompt}]
    order = options.get('input_media_order') or (
        [{'type': 'video'} for _ in videos] + [{'type': 'image'} for _ in images])
    indices = {'image': 0, 'video': 0}
    for item in order:
        kind = item['type']
        if kind not in indices:
            raise ValueError('Unknown media type in input order')
        index = indices[kind]
        indices[kind] += 1
        values, labels = (images, captions) if kind == 'image' else (videos, video_captions)
        if index >= len(values):
            raise ValueError('Media input order does not match supplied media')
        if index < len(labels) and labels[index]:
            parts.append({'type': 'text', 'text': str(labels[index])})
        parts.append({'type': kind + '_url', kind + '_url': {'url': media_url(values[index])}})
    if indices != {'image': len(images), 'video': len(videos)}:
        raise ValueError('Media input order omits supplied media')
    messages = []
    if options.get('system_prompt'):
        messages.append({'role': 'system', 'content': options['system_prompt']})
    messages.append({'role': 'user', 'content': parts if images or videos else prompt})
    payload = {'model': bound.model, 'messages': messages,
               'max_tokens': options.get('max_tokens', 2048)}
    if options.get('temperature') is not None:
        payload['temperature'] = options['temperature']
    response = requests.post(bound.base_url.rstrip('/') + '/chat/completions',
        headers={'Authorization': 'Bearer ' + bound.credential(), 'Content-Type': 'application/json'},
        json=payload, timeout=(20, 600), allow_redirects=False)
    if getattr(response, 'status_code', None) == 402:
        try:
            detail = response.json().get('error', {}).get('message', '')
        except (ValueError, AttributeError):
            detail = ''
        raise RuntimeError('OpenRouter HTTP 402 Payment Required' + (': ' + str(detail)[:500] if detail else ''))
    response.raise_for_status()
    body = response.json()
    choices = body.get('choices') or []
    if not choices or not isinstance(choices[0].get('message', {}).get('content'), str):
        raise ValueError('OpenRouter returned no text content')
    if choices[0].get('finish_reason') not in (None, 'stop'):
        raise RuntimeError('OpenRouter response did not complete: ' + str(choices[0].get('finish_reason')))
    return choices[0]['message']['content']
