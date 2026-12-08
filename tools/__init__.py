"""VOL capabilities; task instructions and sequencing belong to skills."""
from importlib import import_module
import json
from pathlib import Path
from threading import RLock
_ROOT = Path(__file__).resolve().parent
_LOCK = RLock()
_READY = False
_LOADING = False

def ensure_tools():
    global _READY, _LOADING
    with _LOCK:
        if _READY or _LOADING:
            return
        _LOADING = True
        try:
            from tools.registry import register_tool
            for row in json.loads((_ROOT / 'registry.json').read_text())['tools']:
                if row.get('implementation'):
                    module, symbol = row['implementation'].split(':', 1)
                    register_tool(row['name'])(getattr(import_module(module), symbol))
            _READY = True
        finally:
            _LOADING = False
