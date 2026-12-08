"""fal image and video generation endpoints."""
from __future__ import annotations
import os
import re
import time
from pathlib import Path
from urllib.parse import quote
import requests

from models.jobs import journaled_submit, PaidSubmissionRejected
from models.fal_storage import media_url, identity_for_url


def _media(value):
    return media_url(value)


def _request(method, url, key, **kwargs):
    response = requests.request(method, url, headers={'Authorization': 'Key ' + key},
                                timeout=(20, 120), allow_redirects=False, **kwargs)
    response.raise_for_status()
    body = response.json()
    if not isinstance(body, dict):
        raise ValueError('fal returned a non-object response')
    return body


def _queue(bound, endpoint, payload):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+', endpoint) or '..' in endpoint.split('/'):
        raise ValueError('Invalid fal endpoint ID')
    base = bound.base_url.rstrip('/')
    key = bound.credential()
    folder = os.environ.get('VOL_PAID_JOURNAL_DIR')
    if not folder:
        raise ValueError('fal media calls require VOL_PAID_JOURNAL_DIR for safe recovery')

    def submit(data):
        try:
            response = _request('POST', base + '/' + endpoint, key, json=data['payload'])
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code in (400, 401, 403, 404, 422, 429):
                raise PaidSubmissionRejected('fal rejected the submission') from exc
            raise
        return {'id': response.get('request_id')}

    def stable(value):
        if isinstance(value, dict):
            return {k: stable(v) for k, v in value.items()}
        if isinstance(value, list):
            return [stable(v) for v in value]
        return identity_for_url(value) if isinstance(value, str) else value

    import hashlib
    principal = hashlib.sha256(key.encode()).hexdigest()
    signature = {'endpoint': endpoint, 'payload': stable(payload)}
    task = journaled_submit(signature, lambda _: submit({'payload': payload}),
                            folder=Path(folder) / 'fal', provider=bound.fingerprint + ':' + principal)
    request_id = str(task['id'])
    if not re.fullmatch(r'[A-Za-z0-9_-]+', request_id):
        raise ValueError('Invalid fal request ID')
    app = '/'.join(endpoint.split('/')[:2])
    url = base + '/' + app + '/requests/' + quote(request_id, safe='')
    deadline = time.monotonic() + float(os.environ.get('VOL_FAL_TIMEOUT_SECONDS', '1800'))
    while time.monotonic() < deadline:
        status = _request('GET', url + '/status', key).get('status')
        if status == 'COMPLETED':
            return _request('GET', url, key)
        if status not in ('IN_QUEUE', 'IN_PROGRESS'):
            raise RuntimeError('fal request failed or returned unknown status: ' + str(status))
        time.sleep(2)
    raise TimeoutError('fal request is still pending; retry to resume request ' + request_id)


def _gpt_image_size(size, ratio):
    if size in ('1K', '2K', '4K'):
        try:
            a, b = (int(x) for x in ratio.split(':'))
            if min(a, b) <= 0 or max(a, b) / min(a, b) > 3:
                raise ValueError
        except (AttributeError, ValueError):
            raise ValueError('Unsupported GPT Image 2 aspect ratio') from None
        edge = {'1K': 1024, '2K': 2048, '4K': 3840}[size]
        width = max(16, round((edge * a / max(a, b)) / 16) * 16)
        height = max(16, round((edge * b / max(a, b)) / 16) * 16)
        # Small wide/tall images need an enlarged canvas to meet minimum area.
        while width * height < 655360:
            edge += 16
            width = max(16, round((edge * a / max(a, b)) / 16) * 16)
            height = max(16, round((edge * b / max(a, b)) / 16) * 16)
    elif re.fullmatch(r'\d+[xX]\d+', str(size)):
        width, height = map(int, re.split('[xX]', str(size)))
    else:
        raise ValueError('GPT Image 2 size must be 1K, 2K, 4K or WIDTHxHEIGHT')
    if (width % 16 or height % 16 or max(width, height) > 3840 or
        max(width, height) / min(width, height) > 3 or
        not 655360 <= width * height <= 8294400):
        raise ValueError('GPT Image 2 dimensions violate fal size limits')
    return {'width': width, 'height': height}


def _h3_video(bound, prompt, options):
    def paths(name):
        value = options.get(name) or []
        return [value] if isinstance(value, (str, Path)) else list(value)
    first, last = options.get('first_frame_path'), options.get('last_frame_path')
    refs = paths('reference_image_paths') + paths('location_reference_image_paths') + paths('memory_reference_image_paths') + paths('image_references')
    video = options.get('reference_video')
    if (first or last) and (refs or video):
        raise ValueError('MiniMax H3 fal cannot combine hard first/last frames and reference media in one request')
    duration = options.get('duration', 8)
    if isinstance(duration, bool) or not isinstance(duration, int) or not 5 <= duration <= 15:
        raise ValueError('MiniMax H3 duration must be an integer between 5 and 15 seconds')
    ratio = options.get('ratio', '16:9')
    if ratio not in ('21:9', '16:9', '4:3', '1:1', '3:4', '9:16'):
        raise ValueError('Unsupported MiniMax H3 aspect ratio')
    resolution = str(options.get('resolution', '720p')).lower()
    resolutions = {'480p':'480P', '720p':'768P', '768p':'768P', '1080p':'2K', '2k':'2K', '4k':'4K'}
    if resolution not in resolutions:
        raise ValueError('Unsupported MiniMax H3 resolution')
    payload = {'prompt': prompt, 'duration': duration, 'resolution': resolutions[resolution], 'prompt_expansion_mode': 'disabled'}
    if refs or video:
        if len(refs) > 9:
            raise ValueError('MiniMax H3 accepts at most nine image references')
        endpoint = 'minimax/h3/reference-to-video'
        payload['aspect_ratio'] = ratio
        if refs:
            payload['reference_image_urls'] = [_media(x) for x in refs]
        if video:
            payload['reference_video_urls'] = [_media(video)]
    elif first or last:
        endpoint = 'minimax/h3/image-to-video'
        if first:
            payload['image_url'] = _media(first)
        if last:
            payload['end_image_url'] = _media(last)
    else:
        endpoint = 'minimax/h3/text-to-video'
        payload['aspect_ratio'] = ratio
    if options.get('on_final_prompt'):
        options['on_final_prompt'](prompt)
    body = _queue(bound, endpoint, payload)
    result = body.get('video')
    if not isinstance(result, dict) or not result.get('url'):
        raise ValueError('fal returned no generated video URL')
    if video:
        response = requests.get(result['url'], timeout=(20, 600))
        response.raise_for_status()
        return response.content, refs
    return result['url']


def generate_reference(bound, prompt, options):
    """Run an H3 reference request using the resolved fal binding."""
    if not options.get('reference_video'):
        raise ValueError('A reference video is required')
    return _h3_video(bound, prompt, options)


def call(bound, prompt, options):
    kind = bound.kind
    if kind == 'image':
        if bound.model in ('fal-ai/nano-banana-2', 'openai/gpt-image-2'):
            from models.videos import _build_reference_designation
            def paths(name):
                value = options.get(name) or []
                return [value] if isinstance(value, (str, Path)) else list(value)
            ordered, prefix = _build_reference_designation(None, None, paths('reference_image_paths'),
                paths('memory_reference_image_paths'), paths('location_reference_image_paths'), body_text=prompt)
            refs = [value for value, _ in ordered]
            styles = paths('style_reference_image_paths')
            if styles:
                prefix += '\n' + '\n'.join(f'@image{len(refs)+i+1} is style evidence only; preserve subject identity and scene.' for i in range(len(styles)))
                refs.extend(styles)
            limit = 14 if bound.model == 'fal-ai/nano-banana-2' else 16
            if len(refs) > limit:
                raise ValueError(f'fal image model accepts at most {limit} references')
            ratio = options.get('aspect_ratio', '16:9')
            resolution = options.get('size', '2K')
            actual_prompt = prefix + '\n\n' + prompt if prefix else prompt
            if bound.model == 'fal-ai/nano-banana-2':
                if ratio not in ('21:9','16:9','3:2','4:3','5:4','1:1','4:5','3:4','2:3','9:16','4:1','1:4','8:1','1:8') or resolution not in ('0.5K','1K','2K','4K'):
                    raise ValueError('Unsupported fal image aspect ratio or resolution')
                payload = {'prompt': actual_prompt, 'aspect_ratio': ratio, 'resolution': resolution, 'num_images': 1}
            else:
                payload = {'prompt': actual_prompt, 'image_size': _gpt_image_size(resolution, ratio), 'quality': options.get('quality') or 'medium', 'num_images': 1}
                if payload['quality'] not in ('auto', 'low', 'medium', 'high'):
                    raise ValueError('Unsupported GPT Image 2 quality')
            if refs:
                payload['image_urls'] = [_media(value) for value in refs]
            if options.get('on_final_prompt'):
                options['on_final_prompt'](actual_prompt)
            result = _queue(bound, bound.model + ('/edit' if refs else ''), payload)
            images = result.get('images') or []
            if len(images) != 1 or not images[0].get('url'):
                raise ValueError('fal returned no generated image URL')
            return images[0]['url']
        raise ValueError('No fal image schema configured for model: ' + bound.model)
    if kind == 'video':
        if bound.model == 'minimax/h3':
            return _h3_video(bound, prompt, options)
        raise ValueError('No fal video schema configured for model: ' + bound.model)
    raise ValueError('Unsupported fal capability: ' + kind)
