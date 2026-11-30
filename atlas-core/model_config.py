"""Private, revision-checked model settings; no provider connections or secrets."""
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import tempfile
from threading import RLock
from typing import Mapping
from urllib.parse import urlsplit

from model_contract import ProviderSnapshot


class ModelConfigError(ValueError):
    pass


class ModelConfigConflict(ModelConfigError):
    pass


# All store instances in the server share the same serialization boundary.
_LOCK = RLock()
_FIELDS = {'mode', 'provider', 'model', 'endpoint'}
_PROVIDERS = {'codex', 'openai', 'anthropic', 'gemini', 'grok', 'deepseek', 'compatible'}
_MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/+-]{0,199}\Z')


def _validate(data):
    if set(data) != _FIELDS | {'revision'}:
        raise ModelConfigError('Invalid model configuration fields.')
    if type(data['revision']) is not int or data['revision'] < 0:
        raise ModelConfigError('Invalid configuration revision.')
    if data['mode'] not in ('local_only', 'connected'):
        raise ModelConfigError('Invalid reasoning mode.')
    if not isinstance(data['provider'], str) or data['provider'] not in _PROVIDERS:
        raise ModelConfigError('Invalid model provider.')
    if not isinstance(data['model'], str) or not _MODEL.fullmatch(data['model']):
        raise ModelConfigError('Invalid model name.')
    endpoint = data['endpoint']
    if data['provider'] != 'compatible':
        if endpoint is not None:
            raise ModelConfigError('This provider uses its fixed endpoint.')
    else:
        try:
            if not isinstance(endpoint, str) or not endpoint or len(endpoint) > 2048 or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in endpoint) or '\\' in endpoint:
                raise ValueError()
            parsed = urlsplit(endpoint)
            if not parsed.hostname or parsed.username is not None or parsed.password is not None or '?' in endpoint or '#' in endpoint:
                raise ValueError()
            if parsed.scheme != 'https' and not (parsed.scheme == 'http' and parsed.hostname in {'localhost', '127.0.0.1', '::1'}):
                raise ValueError()
            if parsed.port is not None and not 1 <= parsed.port <= 65535:
                raise ValueError()
        except (ValueError, TypeError):
            raise ModelConfigError('Invalid compatible endpoint.') from None
    return ProviderSnapshot(**data)


class ModelConfigStore:
    def __init__(self, data_dir: Path, legacy_settings: Mapping):
        self.path = Path(data_dir) / 'model-connections.json'
        # Read only the relevant legacy field, never retain keys or mutate callers.
        self._default = _validate({'revision': 0, 'mode': 'connected', 'provider': 'codex',
                                   'model': legacy_settings.get('model', 'gpt-6-sol'), 'endpoint': None})

    def snapshot(self) -> ProviderSnapshot:
        with _LOCK:
            try:
                text = self.path.read_text(encoding='utf-8')
            except FileNotFoundError:
                return self._default
            except (OSError, UnicodeError):
                raise ModelConfigError('Could not read model configuration.') from None
            try:
                if len(text) > 8192:
                    raise ValueError()
                data = json.loads(text)
                if not isinstance(data, dict):
                    raise ValueError()
                return _validate(data)
            except (ValueError, TypeError, KeyError):
                raise ModelConfigError('Invalid saved model configuration.') from None

    def update(self, changes: Mapping, expected_revision: int) -> ProviderSnapshot:
        with _LOCK:
            if type(expected_revision) is not int or expected_revision < 0:
                raise ModelConfigError('Invalid expected revision.')
            if not isinstance(changes, Mapping) or set(changes) - _FIELDS:
                raise ModelConfigError('Invalid model configuration fields.')
            current = self.snapshot()
            if current.revision != expected_revision:
                raise ModelConfigConflict('Model configuration changed; reload and retry.')
            data = asdict(current)
            data.update(changes)
            data['revision'] += 1
            new = _validate(data)
            temporary = None
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.path.parent, prefix='.model-', suffix='.tmp', delete=False) as handle:
                    temporary = Path(handle.name)
                    json.dump(asdict(new), handle, sort_keys=True)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, self.path)
            except (OSError, UnicodeError):
                raise ModelConfigError('Could not save model configuration.') from None
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
            return new
