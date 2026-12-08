"""One-way legacy imports for historical programs and saved local checkpoints.

Production modules use ordinary concrete imports and never resolve dependencies
through these maps. Attribute writes are forwarded for legacy mocking clients.
"""
from functools import lru_cache
from importlib import import_module
import importlib.abc
import importlib.util
import json
from pathlib import Path
import sys
import types

@lru_cache(maxsize=1)
def _exports():
    return json.loads(Path(__file__).with_name('compat_exports.json').read_text())

def _value(target):
    module, symbol = target
    loaded = import_module(module)
    return loaded if symbol is None else getattr(loaded, symbol)

class LegacyModule(types.ModuleType):

    def __getattr__(self, name):
        target = _exports().get(self.__name__, {}).get(name)
        if target is None:
            raise AttributeError(name)
        return _value(target)

    def __setattr__(self, name, value):
        target = _exports().get(self.__name__, {}).get(name)
        if target and target[1]:
            setattr(import_module(target[0]), target[1], value)
        else:
            super().__setattr__(name, value)

class LegacyImports(importlib.abc.MetaPathFinder, importlib.abc.Loader):

    def find_spec(self, fullname, path=None, target=None):
        project = Path(__file__).resolve().parents[1]
        actual = project.joinpath(*fullname.split('.'))
        if actual.with_suffix('.py').is_file() or (actual / '__init__.py').is_file():
            return None
        if fullname not in _exports():
            return None
        return importlib.util.spec_from_loader(fullname, self, is_package=any(name.startswith(fullname + '.') for name in _exports()))

    def create_module(self, spec):
        return LegacyModule(spec.name)

    def exec_module(self, module):
        pass

def install():
    if not any((isinstance(finder, LegacyImports) for finder in sys.meta_path)):
        sys.meta_path.insert(0, LegacyImports())
