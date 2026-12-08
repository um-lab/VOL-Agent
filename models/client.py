"""One explicit model/channel client for text, vision, image and video tasks."""
from __future__ import annotations
import time
import traceback
from pathlib import Path
from models.routing import resolve
from models.types import binding_scope


def _paths(value):
    return [value] if isinstance(value, (str, Path)) else list(value or [])


def _invoke(kind, prompt, *, binding=None, channel=None, model=None, require=(), **options):
    bound = resolve(kind, binding=binding, channel=channel, model=model, require=require,
                    options=options.pop('model_options', None))
    started, result, error = time.time(), '', None
    try:
        with binding_scope(bound):
            result = _dispatch(bound, prompt, **options)
        return result
    except Exception:
        error = traceback.format_exc()
        raise
    finally:
        from models.runtime import _record_call
        native_stream = False
        _record_call({'text':'llm','vision':'vlm'}.get(kind,kind), model=bound.model, system_prompt=options.get('system_prompt') or '',
                     user_prompt=prompt, output=result if isinstance(result, str) else '',
                     error=error, elapsed=time.time() - started,
                     extra={**bound.identity, 'binding_identity':bound.identity, 'binding_sha256': bound.fingerprint,
                            'requested_model':model, 'max_tokens':options.get('max_tokens'),
                            'temperature':options.get('temperature'),
                            'preserve_image_resolution':bool(options.get('preserve_image_resolution')),
                            'allow_drop_images':False,
                            'native_stream':native_stream,
                            'media_route':bound.channel+('_native_video' if options.get('videos') else '_image'),
                            'input_media_order':options.get('input_media_order'),
                            'images': list(map(str, options.get('images', []))),
                            'videos': list(map(str, options.get('videos', [])))})


def text(prompt, *, system_prompt='', model=None, channel=None, binding=None, max_tokens=4000, **options):
    return _invoke('text', prompt, system_prompt=system_prompt, model=model, channel=channel,
                   binding=binding, max_tokens=max_tokens, **options)


def vision(prompt, images=None, *, videos=None, system_prompt=None, model=None, channel=None,
           provider=None, binding=None, max_tokens=2048, temperature=0.3, **options):
    from urllib.parse import urlsplit
    supplied_images, videos = _paths(images), _paths(videos)
    images, order = [], []
    image_captions = options.pop('image_captions', None)
    video_captions = options.pop('video_captions', None)
    moved_image_captions, all_video_captions = [], list(video_captions or [])
    order.extend({'input_group':'videos','input_index':i,'type':'video','path':str(path)} for i,path in enumerate(videos))
    for index,path in enumerate(supplied_images):
        name = str(path)
        suffix = Path(urlsplit(name).path).suffix.lower()
        is_video = name.startswith('data:video/') or suffix in {'.mp4','.mov','.webm','.mkv','.avi','.m4v','.mpg','.mpeg'}
        caption = image_captions[index] if image_captions and index < len(image_captions) else None
        if is_video:
            all_video_captions.extend([None] * (len(videos)-len(all_video_captions)))
            videos.append(path)
            all_video_captions.append(caption)
        else:
            images.append(path)
            moved_image_captions.append(caption)
        order.append({'input_group':'images','input_index':index,'type':'video' if is_video else 'image','path':name})
    if image_captions is not None:
        options['image_captions'] = moved_image_captions
    if video_captions is not None or any(all_video_captions):
        options['video_captions'] = all_video_captions
    options['input_media_order'] = order
    if videos:
        # Video review uses its own configured vision model. Ordinary still-image
        # understanding continues to use the standard vision binding.
        from models.routing import configuration
        review = configuration()['bindings'].get('video_review')
        if not review:
            raise ValueError('Configure the video_review model binding for video inputs')
        model, channel, binding = review['model'], review['channel'], None
        provider = None
    required = {'native_video'} if videos else set()
    if len(videos) > 1:
        required.add('multi_video')
    if images:
        required.add('references')
    return _invoke('vision', prompt, system_prompt=system_prompt or '', images=images, videos=videos,
                   model=model, channel=channel or provider, binding=binding, require=required,
                   max_tokens=max_tokens, temperature=temperature, **options)


def image(prompt, *, model=None, channel=None, provider=None, binding=None, **options):
    has_references = any(options.get(key) for key in ('reference_image_paths', 'memory_reference_image_paths',
                                                      'location_reference_image_paths', 'style_reference_image_paths'))
    return _invoke('image', prompt, model=model, channel=channel or provider, binding=binding,
                   require={'references'} if has_references else (), **options)


def video(prompt, *, model=None, channel=None, provider=None, binding=None, **options):
    required = set()
    if options.get('reference_video'):
        required.add('video_reference')
    for key, capability in (('first_frame_path', 'first_frame'), ('last_frame_path', 'last_frame')):
        if options.get(key):
            required.add(capability)
    if any(options.get(k) for k in ('reference_image_paths', 'memory_reference_image_paths',
                                    'location_reference_image_paths', 'image_references')):
        required.add('references')
    return _invoke('video', prompt, model=model, channel=channel or provider, binding=binding,
                   require=required, **options)


def _dispatch(bound, prompt, **options):
    """Adapters see resolved deployment identity, never a filmmaking task role."""
    options = {**bound.options, **options}
    protocol, kind = bound.protocol, bound.kind
    if protocol == 'openrouter':
        from models.adapters.openrouter import call
        return call(bound, prompt, options)
    if protocol == 'fal':
        from models.adapters.fal import call
        return call(bound, prompt, options)
    raise ValueError(f'Protocol {protocol!r} does not implement {kind!r}')


def call_vlm_video(prompt, videos, *, images=None, **options):
    return vision(prompt, images, videos=videos, **options)
