"""Compatibility for the public provider API, including mutable configuration."""
from importlib import import_module
import json
from pathlib import Path
import types
_EXPORTS = json.loads(Path(__file__).with_name('api_exports.json').read_text())

class ProviderAPI(types.ModuleType):

    def __getattr__(self, name):
        target = _EXPORTS.get(name)
        if target is None:
            raise AttributeError(name)
        return getattr(import_module(target[0]), target[1])

    def __setattr__(self, name, value):
        target = _EXPORTS.get(name)
        if target:
            setattr(import_module(target[0]), target[1], value)
        else:
            super().__setattr__(name, value)

    def __delattr__(self, name):
        target = _EXPORTS.get(name)
        if target:
            delattr(import_module(target[0]), target[1])
        else:
            super().__delattr__(name)
