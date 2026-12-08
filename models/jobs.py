from __future__ import annotations
import fcntl
import hashlib
import json
import os
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

class VideoBudgetExhausted(RuntimeError):
    allow_workflow_recovery = False
    pass

class UnknownPaidOutcome(RuntimeError):
    allow_workflow_recovery = False
    pass

class PaidSubmissionRejected(RuntimeError):
    allow_workflow_recovery = False
    'Provider explicitly rejected the request before accepting any task.'

def submission_digest(data, scope, provider=''):
    signature = {'request': data, 'attempt_scope': str(scope)}
    if provider:
        signature['provider'] = provider
    from models.types import current_binding
    bound = current_binding()
    if bound:
        signature['deployment'] = bound.identity
    return hashlib.sha256(json.dumps(signature, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
_SCOPE = ContextVar('paid_attempt_scope', default='')

@contextmanager
def submission_scope(value):
    token = _SCOPE.set(str(value))
    try:
        yield
    finally:
        _SCOPE.reset(token)

def journaled_submit(data: dict, submit, *, folder: Path, provider: str=''):
    """Unknown outcomes reserve budget and never retry POST; accepted IDs resume."""
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    digest = submission_digest(data, _SCOPE.get(), provider)
    path = folder / (digest + '.json')
    with (folder / '.submit.lock').open('a+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        # A scope owns one paid attempt, including across changed prompts or URLs.
        scope = _SCOPE.get()
        if scope:
            scope_key = hashlib.sha256(scope.encode('utf-8')).hexdigest()
            scope_path = folder / ('scope-' + scope_key + '.json')
            scope_record = None
            if scope_path.exists():
                scope_record = json.loads(scope_path.read_text())
                old_digest = scope_record.get('request_sha256')
                if not isinstance(old_digest, str) or len(old_digest) != 64 or any(c not in '0123456789abcdef' for c in old_digest):
                    raise UnknownPaidOutcome('Invalid paid scope record; recover before submitting: ' + str(scope_path))
                old_path = folder / (old_digest + '.json')
                if not old_path.exists():
                    raise UnknownPaidOutcome('Paid scope intent has no submission record; recover before submitting: ' + str(scope_path))
                if old_digest != digest:
                    old_record = json.loads(old_path.read_text())
                    if old_record.get('state') != 'rejected':
                        raise UnknownPaidOutcome('Another paid request already exists for this scope; recover it before submitting: ' + str(old_path))
            if scope_record is None or scope_record['request_sha256'] != digest:
                # Persist the scope first; a crash before the request record is
                # written must fail closed on the next run.
                _state_io_write_json_atomic(scope_path, {'request_sha256': digest})
        if path.exists():
            record = json.loads(path.read_text())
            if record.get('task_id'):
                return {'id': record['task_id']}
            if record.get('state') == 'rejected':
                raise PaidSubmissionRejected('Original request was explicitly rejected: ' + str(path))
            raise UnknownPaidOutcome('Unknown paid outcome; recover original submission, never resubmit: ' + str(path))
        record = {'state': 'submitting', 'model': data.get('model'), 'provider_model': data.get('model'), 'request_sha256': digest, 'pid': os.getpid(), 'provider': provider}
        _state_io_write_json_atomic(path, record)
        try:
            result = submit(data)
            if not isinstance(result, dict) or not result.get('id'):
                raise RuntimeError('Paid response has no recoverable task ID')
        except BaseException as exc:
            record.update(state='rejected' if isinstance(exc, PaidSubmissionRejected) else 'unknown', error=type(exc).__name__)
            _state_io_write_json_atomic(path, record)
            if isinstance(exc, PaidSubmissionRejected):
                raise
            if isinstance(exc, Exception):
                raise UnknownPaidOutcome('Paid submission outcome is unknown: ' + str(path)) from exc
            raise
        record.update(state='accepted', task_id=result['id'])
        _state_io_write_json_atomic(path, record)
        return result
