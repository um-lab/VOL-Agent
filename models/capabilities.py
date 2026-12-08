"""Model features and limits from the same deployment configuration as routing."""
from __future__ import annotations
from pathlib import Path
from models.routing import configuration, resolve


def model_features(model, *, kind=None, channel=None):
    data = configuration()
    name = model
    if name not in data['models']:
        matches = [key for key,value in data['models'].items() if value.get('id') == model]
        if len(matches) == 1:
            name = matches[0]
        else:
            raise ValueError('Declare the model and its features in config/models.json: ' + str(model))
    declared = data['models'][name]
    family = data.get('families', {}).get(declared.get('family'), {})
    caps = set(declared.get('capabilities', family.get('capabilities', [])))
    features = {**family.get('features', {}), **declared.get('features', {})}
    if kind or channel:
        selected_kind = kind or ('video' if 'video' in caps else 'vision' if 'vision' in caps else 'image' if 'image' in caps else 'text')
        bound = resolve(selected_kind, model=name, channel=channel, config=data)
        caps = set(bound.capabilities)
    return {**features, 'capabilities': sorted(caps), 'family': declared.get('family'),
            'model': declared.get('id', name)}


def supports(model, feature, *, kind=None, channel=None):
    features = model_features(model, kind=kind, channel=channel)
    return bool(features.get(feature, feature in features['capabilities']))


def allowed_durations(model):
    return tuple(model_features(model).get('durations', range(4,16)))


def reference_capability(model):
    features = model_features(model, kind='video')
    if not features.get('reference_video') or 'video_reference' not in features['capabilities']:
        raise ValueError('Configured deployment does not support a whole reference video')
    return {**features, 'adapter': features['reference_adapter'],
            'max_image_references': features.get('max_reference_images')}


def vlm_accepts_native_video(model):
    return supports(model or configuration()['bindings']['vision']['model'], 'native_video', kind='vision')


def resolve_video_vlm(model=None, *, n_videos=1):
    # Video observations are routed independently of still-image VLM selection.
    data = configuration()
    selected = data['bindings'].get('video_review')
    if not selected:
        raise ValueError('Configure the video_review model binding for video inputs')
    require = ['native_video'] + (['multi_video'] if n_videos > 1 else [])
    resolve('vision', binding='video_review', require=require, config=data)
    return selected['model']


def supports_first_last_frame(model):
    return supports(model, 'last_frame')


def supports_reference_image(model):
    return supports(model, 'references')


def supports_native_first_with_reference(model):
    return bool(model_features(model).get('native_first_with_reference'))


def max_reference_images(model):
    value = model_features(model).get('max_reference_images')
    return float('inf') if value is None else value


_GEN_IMAGE_MAX_RETRY = 1
_GEN_IMAGE_BACKOFF = 8

def order_reference_images(first_frame_path: Path | None, last_frame_path: Path | None, ref_paths: list[Path], memory_ref_paths: list[Path] | None=None, location_ref_paths: list[Path] | None=None) -> list[tuple[Path, str]]:
    raw: list[tuple[Path, str]] = []
    if first_frame_path is not None:
        raw.append((first_frame_path, 'first'))
    if last_frame_path is not None:
        raw.append((last_frame_path, 'last'))
    raw += [(p, 'ref') for p in ref_paths]
    raw += [(p, 'location_ref') for p in location_ref_paths or []]
    raw += [(p, 'memory_ref') for p in memory_ref_paths or []]
    ordered: list[tuple[Path, str]] = []
    seen: set[str] = set()
    for p, role in raw:
        key = str(Path(p))
        if key in seen:
            continue
        seen.add(key)
        ordered.append((p, role))
    return ordered
REFERENCE_ROLE_NOTES: dict[str, str] = {'first': 'the FIRST frame of this shot.', 'last': 'the LAST frame of this shot.', 'ref': 'the character/prop identity reference for this shot — keep appearance consistent with it, do not reproduce it verbatim.', 'location_ref': "the LOCATION REFERENCE plate for this scene. Treat it as a SPATIAL BLUEPRINT / floor-plan render, NOT a photograph taken by any camera that could ever film this shot — its own vantage point is fictional and must never be copied. Its ELEVATED, OBLIQUE, DOWNWARD-LOOKING, BIRD'S-EYE-LIKE framing exists purely so the whole room reads on one plate; that specific high/oblique/overhead framing is the single most common thing this reference leaks into a shot by mistake, so name it explicitly to yourself and refuse it: do NOT reproduce this elevated oblique bird's-eye angle, do NOT use this plate as a starting/first frame, and do NOT inherit its composition or color grading. Take ONLY its room layout, architecture, and anchor object — this shot's own eye-level (or beat-specified) framing, camera angle, and lighting always take priority over this plate's framing.", 'memory_ref': "an archived VISUAL MEMORY of this location from an EARLIER, DIFFERENT moment in the story — use only as a loose background hint (layout / props / lighting), do NOT reproduce it verbatim or copy its composition or characters' poses; this shot's own action and framing always take priority."}
