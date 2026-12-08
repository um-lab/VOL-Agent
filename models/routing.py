"""Declarative deployment selection. Business code never guesses a channel."""
from __future__ import annotations
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from models.types import ModelBinding

DEFAULT_CONFIG = Path(__file__).resolve().parents[1] / 'config/models.json'
KINDS = frozenset({'text', 'vision', 'image', 'video'})
_ENV_CHANNEL = {'text': 'VOL_LLM_CHANNEL', 'vision': 'VOL_VLM_CHANNEL',
                'image': 'VOL_IMAGE_CHANNEL', 'video': 'VOL_VIDEO_CHANNEL'}


def configuration(path=None):
    source = Path(path or _CONFIG_PATH.get() or os.environ.get('VOL_MODELS_CONFIG') or DEFAULT_CONFIG)
    data = json.loads(source.read_text(encoding='utf-8'))
    for key in ('channels', 'models', 'bindings'):
        if not isinstance(data.get(key), dict):
            raise ValueError('Model configuration requires a ' + key + ' mapping')
    return data


def resolve(kind, *, binding=None, channel=None, model=None, require=(), config=None, options=None):
    if kind not in KINDS:
        raise ValueError('Unknown model call kind: ' + str(kind))
    data = configuration() if config is None else config
    name = binding or kind
    selected = dict(data['bindings'].get(name) or {})
    if binding and not selected:
        raise ValueError('Unknown model binding: ' + str(binding))
    model = model or selected.get('model')
    if isinstance(model, str) and model not in data['models']:
        matches = [key for key, spec in data['models'].items() if spec.get('id') == model]
        if len(matches) == 1:
            model = matches[0]
    if not isinstance(model, str) or model not in data['models']:
        raise ValueError('Declare the requested model in config/models.json: ' + str(model))
    declared = data['models'][model]
    family = dict(data.get('families', {}).get(declared.get('family'), {}))
    spec = {**family, **declared}
    channel = channel or _CHANNELS.get().get(kind) or os.environ.get(_ENV_CHANNEL[kind]) or None
    if channel is None and not binding:
        channel = spec.get('routes', {}).get(kind)
    channel = channel or selected.get('channel')
    if channel not in data['channels']:
        raise ValueError('Unknown model channel: ' + str(channel))
    deployment = data['channels'][channel]
    allowed = deployment.get('models',{}).get(kind)
    if allowed is not None and spec.get('id',model) not in allowed:
        raise ValueError('Configured channel does not expose this model for ' + kind)
    capabilities = frozenset(spec.get('capabilities', ())) & frozenset(deployment.get('capabilities', ()))
    required = {kind, *require}
    missing = required - capabilities
    if missing:
        raise ValueError('Model/channel binding lacks capabilities: ' + ', '.join(sorted(missing)))
    raw_url = os.environ.get(deployment.get('base_url_env', '')) or deployment.get('base_url', '')
    base_url = os.path.expandvars(raw_url).rstrip('/')
    if '$' in base_url:
        raise ValueError('Unresolved environment variable in channel base_url')
    if base_url:
        parsed = urlsplit(base_url)
        if parsed.scheme not in ('http', 'https') or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('Channel base_url must be HTTP(S) without embedded credentials, query or fragment')
    protocol = deployment.get('protocol')
    if protocol not in ('fal', 'openrouter'):
        raise ValueError('Only fal and OpenRouter model channels are supported')
    expected = {'fal': {'fal.run', 'queue.fal.run'}, 'openrouter': {'openrouter.ai'}}
    parsed = urlsplit(base_url)
    if parsed.scheme != 'https' or parsed.hostname not in expected[protocol] or parsed.port not in (None, 443):
        raise ValueError('Model channel endpoint must be an official fal or OpenRouter HTTPS endpoint')
    merged = {**deployment.get('options', {}), **spec.get('options', {}), **selected.get('options', {}), **(options or {})}
    return ModelBinding(channel=channel, model=spec.get('id', model), protocol=protocol,
                        kind=kind, base_url=base_url, capabilities=capabilities, options=merged,
                        api_key_env=deployment.get('api_key_env'))


from contextlib import contextmanager
from contextvars import ContextVar
_CONFIG_PATH = ContextVar('model_config_path', default=None)
_CHANNELS = ContextVar('model_channels', default={})


@contextmanager
def use_model_config(path=None, *, channels=None):
    """Scope a run's deployment settings without mutating process-global URLs."""
    config_token = _CONFIG_PATH.set(str(Path(path).resolve()) if path else _CONFIG_PATH.get())
    channel_token = _CHANNELS.set({**_CHANNELS.get(), **{k: v for k, v in (channels or {}).items() if v}})
    try:
        configuration()
        yield selection_identity()
    finally:
        _CHANNELS.reset(channel_token)
        _CONFIG_PATH.reset(config_token)


def selection_identity():
    """Freeze resolved non-secret endpoint and channel choices, including env overlays."""
    import hashlib
    document = configuration()
    endpoints = {}
    for name,deployment in document['channels'].items():
        value = os.environ.get(deployment.get('base_url_env','')) or deployment.get('base_url','')
        value = os.path.expandvars(value).rstrip('/')
        if value:
            parsed = urlsplit(value)
            if '$' in value or parsed.scheme not in ('http','https') or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ValueError('Invalid or unresolved channel endpoint: ' + name)
        endpoints[name] = value
    environment = {kind:os.environ.get(variable) or None for kind,variable in _ENV_CHANNEL.items()}
    return {'configuration_sha256':hashlib.sha256(json.dumps(document,sort_keys=True).encode()).hexdigest(),
            'channels':{**environment, **_CHANNELS.get()}, 'endpoints':endpoints}
