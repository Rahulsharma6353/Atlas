"""Task-based multi-model routing for Atlas (simple/voice -> fast local, complex -> cloud API)."""
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import tempfile
from threading import RLock

from model_catalog import catalog
from model_config import _MODEL, _PROVIDERS
from model_contract import ProviderSnapshot

_LOCK = RLock()
_CLOUD_PRIORITY = ('deepseek', 'anthropic', 'codex', 'openai', 'gemini', 'grok')
_LANES = ('simple', 'complex', 'voice')
_DEFAULT_ROUTING = {
    'enabled': True,
    'simple': {'provider': 'compatible', 'model': 'atlas-agent:latest'},
    'complex': {'provider': 'auto_cloud', 'model': ''},
    'voice': {'provider': 'compatible', 'model': 'atlas-agent:latest'},
}

_COMPLEX_RE = re.compile(
    r'\b(?:'
    r'code|coding|script|python|javascript|typescript|html|css|react|flutter|dart|sql|regex|'
    r'debug|debugging|refactor|architect|architecture|algorithm|api|database|schema|backend|frontend|'
    r'function|class|bug|traceback|stack\s*trace|compile|build\s+an?\s+(?:app|site|website|tool|bot|system)|'
    r'edit\s+atlas|modify\s+atlas|implement|program|deploy|docker|kubernetes|'
    r'analyze|analysis|compare|comparison|research|verify\s+whether|fact\s*check|deep\s+dive|'
    r'detailed|comprehensive|step[\s-]+by[\s-]+step|strategy|business\s+plan|essay|report|proposal|'
    r'explain\s+in\s+detail|prove|theorem|equation|calculate|formula|financial\s+model|'
    r'workflow|automate|automation|multi[\s-]+step|plan\s+a\s+project|write\s+a\s+(?:long|full|complete|detailed)'
    r')\b',
    re.I,
)


def classify_task(message: str, *, source: str = 'chat', task_context=None) -> str:
    """Classify a turn into 'complex', 'voice', or 'simple'."""
    text = (message or '').strip()
    if task_context and isinstance(task_context, dict) and task_context.get('delegated'):
        return 'complex'
    if len(text) >= 220 or text.count('\n') >= 2 or len(text.split()) >= 38:
        return 'complex'
    if _COMPLEX_RE.search(text):
        return 'complex'
    if source == 'voice':
        return 'voice'
    return 'simple'


def _path(data_dir) -> Path:
    return Path(data_dir) / 'model-routing.json'


def _validate_lane(entry, *, allow_auto_cloud=False, allow_same_simple=False):
    if not isinstance(entry, dict):
        raise ValueError('Invalid routing lane')
    provider = str(entry.get('provider', '') or '').strip()
    model = str(entry.get('model', '') or '').strip()
    special = {'primary'}
    if allow_auto_cloud:
        special.add('auto_cloud')
    if allow_same_simple:
        special.add('same_simple')
    if provider in special:
        return {'provider': provider, 'model': ''}
    if provider not in _PROVIDERS:
        raise ValueError(f'Unsupported routing provider: {provider}')
    if not _MODEL.fullmatch(model):
        raise ValueError(f'Invalid routing model: {model}')
    return {'provider': provider, 'model': model}


def load_routing(data_dir) -> dict:
    with _LOCK:
        path = _path(data_dir)
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(raw, dict):
                raise ValueError()
            return {
                'enabled': raw.get('enabled', True) is not False,
                'simple': _validate_lane(raw.get('simple', _DEFAULT_ROUTING['simple'])),
                'complex': _validate_lane(raw.get('complex', _DEFAULT_ROUTING['complex']), allow_auto_cloud=True),
                'voice': _validate_lane(raw.get('voice', _DEFAULT_ROUTING['voice']), allow_same_simple=True),
            }
        except (OSError, ValueError, TypeError):
            return {
                'enabled': True,
                'simple': dict(_DEFAULT_ROUTING['simple']),
                'complex': dict(_DEFAULT_ROUTING['complex']),
                'voice': dict(_DEFAULT_ROUTING['voice']),
            }


def save_routing(data_dir, payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError('Invalid routing payload')
    with _LOCK:
        current = load_routing(data_dir)
        updated = {
            'enabled': bool(payload['enabled']) if 'enabled' in payload else current['enabled'],
            'simple': _validate_lane(payload['simple']) if 'simple' in payload else current['simple'],
            'complex': _validate_lane(payload['complex'], allow_auto_cloud=True) if 'complex' in payload else current['complex'],
            'voice': _validate_lane(payload['voice'], allow_same_simple=True) if 'voice' in payload else current['voice'],
        }
        path = _path(data_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, prefix='.route-', suffix='.tmp', delete=False) as fh:
                temp = Path(fh.name)
                json.dump(updated, fh, indent=2, sort_keys=True)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(temp, path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
        return updated


def _pick_best_cloud(data_dir, signed_in: set[str], listed: dict) -> tuple[str, str] | None:
    for provider in _CLOUD_PRIORITY:
        if provider not in signed_in:
            continue
        models = listed.get(provider) or []
        if models:
            return provider, models[0]['id']
    return None


def _snapshot_for(provider: str, model: str, primary: ProviderSnapshot) -> ProviderSnapshot:
    endpoint = None
    if provider == 'compatible':
        endpoint = primary.endpoint if primary.provider == 'compatible' and primary.endpoint else 'http://127.0.0.1:11434/v1'
    return ProviderSnapshot(primary.revision, 'connected', provider, model, endpoint)


def _is_available(provider: str, model: str, signed_in: set[str], listed: dict) -> bool:
    if provider == 'compatible':
        local_ids = {m['id'] for m in (listed.get('compatible') or [])}
        return bool(local_ids) and (model in local_ids or bool(local_ids))
    return provider in signed_in


def resolve_lane(data_dir, lane: str, primary: ProviderSnapshot, signed_in: set[str], *, listed=None) -> tuple[ProviderSnapshot, str]:
    """Resolve a lane ('simple', 'complex', 'voice') into an executable ProviderSnapshot + description."""
    if primary.mode == 'local_only':
        return primary, 'local_only'
    strict_local_privacy = False
    try:
        s_file = Path(data_dir) / 'settings.json'
        if s_file.is_file():
            strict_local_privacy = str(json.loads(s_file.read_text(encoding='utf-8')).get('privacy_mode') or '').lower() == 'local_only'
    except Exception:
        pass
    cfg = load_routing(data_dir)
    if not cfg.get('enabled', True):
        return primary, 'primary'
    listed = listed if listed is not None else catalog(data_dir)
    spec = cfg.get(lane) or {'provider': 'primary', 'model': ''}
    if lane == 'voice' and spec.get('provider') == 'same_simple':
        spec = cfg.get('simple') or {'provider': 'primary', 'model': ''}
    provider = spec.get('provider', 'primary')
    model = spec.get('model', '')

    if strict_local_privacy and provider != 'compatible':
        local_models = listed.get('compatible') or []
        if primary.provider == 'compatible':
            return primary, 'local_privacy_primary'
        if local_models:
            return _snapshot_for('compatible', local_models[0]['id'], primary), f'local_privacy:{local_models[0]["id"]}'
        return primary, 'local_privacy_primary'

    if provider == 'primary':
        return primary, 'primary'
    if provider == 'auto_cloud':
        picked = _pick_best_cloud(data_dir, signed_in, listed)
        if picked:
            return _snapshot_for(picked[0], picked[1], primary), f'auto_cloud:{picked[0]}/{picked[1]}'
        return primary, 'primary_fallback'
    if provider == 'compatible':
        local_models = listed.get('compatible') or []
        if local_models:
            chosen = model if any(m['id'] == model for m in local_models) else local_models[0]['id']
            return _snapshot_for('compatible', chosen, primary), f'local:{chosen}'
        return primary, 'primary_fallback'
    if _is_available(provider, model, signed_in, listed):
        return _snapshot_for(provider, model, primary), f'route:{provider}/{model}'
    return primary, 'primary_fallback'


def choose_snapshot(data_dir, message: str, primary: ProviderSnapshot, signed_in: set[str],
                    *, source: str = 'chat', task_context=None, listed=None) -> tuple[ProviderSnapshot, str, str]:
    """Return (snapshot, lane, reason) for a user turn."""
    lane = classify_task(message, source=source, task_context=task_context)
    snap, reason = resolve_lane(data_dir, lane, primary, signed_in, listed=listed)
    return snap, lane, reason


def routing_summary(data_dir, primary: ProviderSnapshot, signed_in: set[str]) -> dict:
    """Return saved config plus live resolved target for each lane (for Settings -> AI accounts UI)."""
    cfg = load_routing(data_dir)
    listed = catalog(data_dir)
    resolved = {}
    for lane in _LANES:
        snap, reason = resolve_lane(data_dir, lane, primary, signed_in, listed=listed)
        resolved[lane] = {
            'provider': snap.provider,
            'model': snap.model,
            'reason': reason,
        }
    return {'config': cfg, 'resolved': resolved}
