from __future__ import annotations
from pathlib import Path

def _build_reference_designation(first_frame_path: Path | None, last_frame_path: Path | None, ref_paths: list[Path], memory_ref_paths: list[Path] | None=None, location_ref_paths: list[Path] | None=None, body_text: str='') -> tuple[list[tuple[Path, str]], str]:
    from models.capabilities import REFERENCE_ROLE_NOTES as _local_REFERENCE_ROLE_NOTES
    from models.capabilities import order_reference_images as _local_order_reference_images
    ordered = _local_order_reference_images(first_frame_path, last_frame_path, ref_paths, memory_ref_paths, location_ref_paths)

    def _already_bound(ns: list[int]) -> bool:
        return bool(ns) and all((f'@image{n}' in body_text for n in ns))
    designations: list[str] = []
    for role, note in _local_REFERENCE_ROLE_NOTES.items():
        ns = [n for n, (_, r) in enumerate(ordered, start=1) if r == role]
        if ns and (not _already_bound(ns)):
            tags = ', '.join((f'@image{n}' for n in ns))
            designations.append(f'Use {tags} as {note}')
    prefix = ' '.join(designations) + ' ' if designations else ''
    return (ordered, prefix)

from models.settings import VIDEO_RESOLUTION as _local_VIDEO_RESOLUTION
from models.images import VIDEO_MODEL as _local_VIDEO_MODEL

from models.images import IMAGE_MODEL as _local_IMAGE_MODEL

def run_segment_image_first(seg_name: str, prompt_file: Path, png_out: Path, video_out: Path, duration: int, image_model: str=_local_IMAGE_MODEL, video_model: str=_local_VIDEO_MODEL, ratio: str='16:9', resolution: str=_local_VIDEO_RESOLUTION, image_reference_paths: list[Path] | None=None, extra_reference_paths: list[Path] | None=None, normalize_first_frame: bool=True):
    from models.images import gen_image as _local_gen_image
    from models.images import parse_prompt_file as _local_parse_prompt_file
    from models.media import download as _local_download
    from models.media import resize_image_to as _local_resize_image_to
    from models.media import resolution_to_wh as _local_resolution_to_wh
    parts = _local_parse_prompt_file(prompt_file)
    if 'IMAGE' not in parts:
        raise RuntimeError(f'{prompt_file} missing IMAGE PROMPT section. sections found: {list(parts.keys())}')
    if 'VIDEO' not in parts:
        raise RuntimeError(f'{prompt_file} missing VIDEO PROMPT section. sections found: {list(parts.keys())}')
    if png_out.exists() and png_out.stat().st_size > 0:
        print(f'[{seg_name}] reuse existing image {png_out}')
    else:
        img_refs = list(image_reference_paths or [])
        from models.jobs import submission_scope
        with submission_scope(str(png_out.resolve())):
            img_url = _local_gen_image(parts['IMAGE'], model=image_model, aspect_ratio=ratio, reference_image_paths=img_refs or None)
        _local_download(img_url, png_out)
    if normalize_first_frame:
        target_w, target_h = _local_resolution_to_wh(resolution, ratio=ratio)
        _local_resize_image_to(png_out, png_out, target_w, target_h)
    if video_out.exists() and video_out.stat().st_size > 0:
        print(f'[{seg_name}] reuse existing video {video_out}')
        return
    extra_refs = list(extra_reference_paths or [])
    from models.jobs import submission_scope
    with submission_scope(str(video_out.resolve())):
        if extra_refs:
            all_refs = [png_out] + extra_refs
            vid_url = gen_video(parts['VIDEO'], reference_image_paths=all_refs, duration=duration, ratio=ratio, resolution=resolution, model=video_model)
        else:
            vid_url = gen_video(parts['VIDEO'], first_frame_path=png_out, duration=duration, ratio=ratio, resolution=resolution, model=video_model)
    _local_download(vid_url, video_out)

def run_segment_autoregressive(seg_name: str, prompt_file: Path, prev_video: Path, png_first: Path, video_out: Path, duration: int, video_model: str=_local_VIDEO_MODEL, ratio: str='16:9', resolution: str=_local_VIDEO_RESOLUTION, extra_reference_paths: list[Path] | None=None):
    from models.images import parse_prompt_file as _local_parse_prompt_file
    from models.media import download as _local_download
    from models.media import extract_last_frame as _local_extract_last_frame
    parts = _local_parse_prompt_file(prompt_file)
    if 'VIDEO' not in parts:
        raise RuntimeError(f'{prompt_file} missing VIDEO PROMPT section. sections found: {list(parts.keys())}')
    if png_first.exists() and png_first.stat().st_size > 0:
        print(f'[{seg_name}] reuse existing first-frame image {png_first}')
    else:
        if not prev_video.exists():
            raise RuntimeError(f"prev video missing: {prev_video}{' (an autoregressive segment requires the previous video)'}")
        _local_extract_last_frame(prev_video, png_first)
    if video_out.exists() and video_out.stat().st_size > 0:
        print(f'[{seg_name}] reuse existing video {video_out}')
        return
    extra_refs = list(extra_reference_paths or [])
    from models.jobs import submission_scope
    with submission_scope(str(video_out.resolve())):
        if extra_refs:
            all_refs = [png_first] + extra_refs
            vid_url = gen_video(parts['VIDEO'], reference_image_paths=all_refs, duration=duration, ratio=ratio, resolution=resolution, model=video_model)
        else:
            vid_url = gen_video(parts['VIDEO'], first_frame_path=png_first, duration=duration, ratio=ratio, resolution=resolution, model=video_model)
    _local_download(vid_url, video_out)


def gen_video(video_prompt, first_frame_path=None, last_frame_path=None, reference_image_paths=None,
              memory_reference_image_paths=None, location_reference_image_paths=None, duration=12,
              ratio='16:9', resolution='720p', model=None, on_final_prompt=None,
              channel=None, provider=None, binding=None):
    from models.client import video
    return video(video_prompt, first_frame_path=first_frame_path, last_frame_path=last_frame_path,
                 reference_image_paths=reference_image_paths, memory_reference_image_paths=memory_reference_image_paths,
                 location_reference_image_paths=location_reference_image_paths, duration=duration, ratio=ratio,
                 resolution=resolution, model=model, on_final_prompt=on_final_prompt,
                 channel=channel or provider, binding=binding)
