"""Process-wide endpoint leases, reentrant across nested Blender operations."""
import fcntl
import functools
import hashlib
import json
import os
from pathlib import Path
import threading
import time
_ROOT = Path(os.environ.get('VOL_STAGE_LOCK_ROOT') or Path(__file__).resolve().parents[1] / 'results' / '.stage_resources')
_guard = threading.RLock()
_held = {}

def resource_stage(kind):

    def decorate(function):

        @functools.wraps(function)
        def wrapped(*args, **kwargs):
            if kind == 'blender':
                from tools.blender_remote import endpoint
                host, port = endpoint(kwargs.get('host'), kwargs.get('port'))
                key = f'blender:{host}:{port}'
            else:
                from models.routing import resolve
                bound = resolve('video')
                key = 'video:' + bound.base_url
            _ROOT.mkdir(parents=True, exist_ok=True)
            path = _ROOT / (hashlib.sha256(key.encode()).hexdigest()[:24] + '.lock')
            state = _ROOT / f'{os.getpid()}.json'

            def record(status):
                temp = state.with_suffix('.writing')
                temp.write_text(json.dumps(dict(pid=os.getpid(), resource=key, stage=function.__name__, status=status, updated_at=time.time(), run=os.environ.get('VOL_LLM_LOG_DIR'))))
                temp.replace(state)
            with _guard:
                if key in _held:
                    return function(*args, **kwargs)
                record('waiting')
                print(f'[resource] waiting {key} stage={function.__name__}', flush=True)
                with path.open('a+') as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    _held[key] = True
                    record('active')
                    print(f'[resource] acquired {key} stage={function.__name__}', flush=True)
                    try:
                        return function(*args, **kwargs)
                    finally:
                        del _held[key]
                        record('released')
                        fcntl.flock(lock, fcntl.LOCK_UN)
        return wrapped
    return decorate

def operation_budget(*, limit_env, ledger_env):
    """Opt-in, persistent call budget shared by isolated source checkouts."""

    def decorate(function):

        @functools.wraps(function)
        def wrapped(*args, **kwargs):
            raw_limit, raw_path = (os.environ.get(limit_env), os.environ.get(ledger_env))
            if raw_limit is None and raw_path is None:
                return function(*args, **kwargs)
            if not raw_path or not raw_limit or (not raw_limit.isdecimal()) or (int(raw_limit) < 1):
                raise ValueError('Operation budget needs a positive limit and ledger path')
            limit = int(raw_limit)
            path = Path(raw_path).expanduser().resolve()
            path.parent.mkdir(parents=True, exist_ok=True)

            def update(change):
                with path.with_suffix(path.suffix + '.lock').open('a+') as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    state = json.loads(path.read_text()) if path.exists() else {'limit': limit, 'attempts': []}
                    if state['limit'] != limit:
                        raise ValueError('An existing operation budget cannot be changed')
                    value = change(state)
                    temp = path.with_suffix('.writing')
                    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + '\n')
                    temp.replace(path)
                    return value

            def reserve(state):
                if len(state['attempts']) >= limit:
                    raise RuntimeError(f'Operation budget exhausted ({limit} calls)')
                number = len(state['attempts']) + 1
                state['attempts'].append({'number': number, 'operation': function.__name__, 'status': 'running', 'started_at': time.time(), 'run': os.environ.get('VOL_LLM_LOG_DIR'), 'paths': [str(value) for value in args if isinstance(value, Path)]})
                return number
            number = update(reserve)
            try:
                result = function(*args, **kwargs)
            except BaseException:
                update(lambda state: state['attempts'][number - 1].update(status='failed', finished_at=time.time()))
                raise
            update(lambda state: state['attempts'][number - 1].update(status='complete', finished_at=time.time()))
            return result
        return wrapped
    return decorate
