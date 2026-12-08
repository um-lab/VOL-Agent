"""Resolved, immutable deployment identity shared by all model protocols."""
from __future__ import annotations
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import hashlib
import json
import os


@dataclass(frozen=True)
class ModelBinding:
    channel: str
    model: str
    protocol: str
    kind: str
    base_url: str
    capabilities: frozenset[str]
    options: dict = field(default_factory=dict)
    api_key_env: str | list[str] | None = None

    def credential(self):
        names = [self.api_key_env] if isinstance(self.api_key_env, str) else self.api_key_env or []
        for name in names:
            if os.environ.get(name):
                return os.environ[name]
        if self.api_key_env:
            raise RuntimeError('Missing credential environment variable: ' + ', '.join(names))
        return ''

    @property
    def identity(self):
        # Credential values are intentionally excluded from logs and cache identities.
        return {'channel': self.channel, 'model': self.model, 'protocol': self.protocol,
                'kind': self.kind, 'base_url': self.base_url, 'options': self.options,
                'api_key_env': self.api_key_env}

    @property
    def fingerprint(self):
        return hashlib.sha256(json.dumps(self.identity, sort_keys=True).encode()).hexdigest()


_CURRENT = ContextVar('model_binding', default=None)


def current_binding():
    return _CURRENT.get()


@contextmanager
def binding_scope(binding):
    token = _CURRENT.set(binding)
    try:
        yield binding
    finally:
        _CURRENT.reset(token)


def _is_content_blocked_error(exc: BaseException) -> bool:
    s = str(exc).lower()
    keywords = ('blocked by model', 'blocked by safety', 'image_prohibited_content', 'prohibited_content', 'blockreason', 'safety filter', 'moderation_blocked', 'rejected by the safety system', 'image_generation_user_error', 'content_policy_violation', 'content policy', 'safety system', 'responsible ai', 'raimediafilteredcount', 'usage guidelines', 'were filtered out', 'privacyinformation', 'inputimagesensitivecontentdetected', 'may contain real person')
    return any((k in s for k in keywords))
