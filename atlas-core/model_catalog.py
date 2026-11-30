"""Top text models for the AI accounts page. Codex is read from the local cache; local Ollama models are discovered dynamically."""
import json
import re
import time
import urllib.request
from pathlib import Path

from model_config import _MODEL

_LEVELS = ('Frontier', 'Workhorse', 'Balanced', 'Fast')
_EFFORT = re.compile(r'[a-z]{1,16}\Z')
_CACHE = {}
_OLLAMA_CACHE = {'ts': 0.0, 'rows': []}
# ponytail: static flagship ids, refresh when a provider ships a new top model
_STATIC = {
    'grok': (
        ('grok-4.7', 'Grok 4.7', 'Frontier', ('low', 'medium', 'high', 'xhigh')),
        ('grok-4.6', 'Grok 4.6', 'Frontier', ('low', 'medium', 'high', 'xhigh')),
        ('grok-4.5', 'Grok 4.5', 'Frontier', ('low', 'medium', 'high')),
        ('grok-4.3', 'Grok 4.3', 'Workhorse', ()),
        ('grok-build-0.1', 'Grok Build 0.1', 'Workhorse', ()),
        ('grok-4.20-0309-reasoning', 'Grok 4.20 Reasoning', 'Workhorse', ()),
        ('grok-4.20-multi-agent-0309', 'Grok 4.20 Multi-agent', 'Workhorse', ('low', 'medium', 'high', 'xhigh')),
        ('grok-4.20-0309-non-reasoning', 'Grok 4.20', 'Fast', ()),
    ),
    'openai': (
        ('gpt-6-astra', 'GPT-6 Astra', 'Frontier', ('low', 'medium', 'high', 'xhigh', 'max')),
        ('gpt-6.1-sol', 'GPT-6.1 Sol', 'Workhorse', ('low', 'medium', 'high', 'xhigh', 'max')),
        ('gpt-6-luna', 'GPT-6 Luna', 'Fast', ('none', 'low', 'medium', 'high', 'xhigh', 'max')),
    ),
    'anthropic': (
        ('claude-fable-5-1', 'Claude Fable 5.1', 'Frontier', ('low', 'medium', 'high', 'xhigh', 'max')),
        ('claude-opus-5-5', 'Claude Opus 5.5', 'Workhorse', ('low', 'medium', 'high', 'xhigh')),
        ('claude-sonnet-5-5', 'Claude Sonnet 5.5', 'Balanced', ('low', 'medium', 'high', 'xhigh')),
        ('claude-haiku-5-5', 'Claude Haiku 5.5', 'Fast', ('low', 'medium', 'high', 'xhigh')),
    ),
    'gemini': (
        ('gemini-3.1-pro-preview', 'Gemini 3.1 Pro', 'Frontier', ()),
        ('gemini-2.5-pro', 'Gemini 2.5 Pro', 'Frontier', ()),
        ('gemini-3.8-flash', 'Gemini 3.8 Flash', 'Workhorse', ()),
        ('gemini-2.5-flash', 'Gemini 2.5 Flash', 'Fast', ()),
    ),
    'deepseek': (
        ('deepseek-reasoner', 'DeepSeek Reasoner', 'Frontier', ()),
        ('deepseek-chat', 'DeepSeek Chat', 'Workhorse', ()),
    ),
}


def _efforts(value):
    if not isinstance(value, (list, tuple)):
        return []
    names = []
    for item in value:
        effort = item.get('effort') if isinstance(item, dict) else item
        if isinstance(effort, str) and _EFFORT.fullmatch(effort) and effort not in names:
            names.append(effort)
        if len(names) == 8:
            break
    return names


def _name(value, fallback):
    if isinstance(value, str):
        text = ' '.join(value.split())
        if text and len(text) <= 80 and all(ord(c) >= 32 for c in text):
            return text
    return fallback


def _row(model_id, name, level, efforts):
    if not isinstance(model_id, str) or not _MODEL.fullmatch(model_id) or level not in _LEVELS:
        return None
    return {'id': model_id, 'name': _name(name, model_id), 'level': level, 'efforts': _efforts(efforts)}


def _level(description):
    text = description.lower() if isinstance(description, str) else ''
    if 'frontier' in text or 'most demanding' in text or 'most capable' in text:
        return 'Frontier'
    if 'fast' in text or 'affordable' in text or 'efficient' in text:
        return 'Fast'
    if 'balanced' in text or 'straightforward' in text:
        return 'Balanced'
    return 'Workhorse'


def codex_models(path):
    """Listed Codex models only. Instruction blobs in the cache never leave this function."""
    path = Path(path)
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return []
    hit = _CACHE.get(path)
    if hit and hit[0] == stamp:
        return hit[1]
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        models = data.get('models') if isinstance(data, dict) else None
    except (OSError, UnicodeError, ValueError, TypeError):
        models = None
    rows = []
    for model in models or []:
        if not isinstance(model, dict) or model.get('visibility') != 'list':
            continue
        row = _row(model.get('slug'), model.get('display_name'), _level(model.get('description')), model.get('supported_reasoning_levels'))
        if row:
            priority = model.get('priority')
            rows.append((priority if type(priority) is int else 99, row))
    rows.sort(key=lambda item: (_LEVELS.index(item[1]['level']), item[0], item[1]['id']))
    compact = [row for _, row in rows]
    _CACHE[path] = (stamp, compact)
    return compact


def _static(provider):
    rows = []
    for model_id, name, level, efforts in _STATIC[provider]:
        row = _row(model_id, name, level, efforts)
        if row:
            rows.append(row)
    return rows


def ollama_models(endpoint='http://127.0.0.1:11434', *, force=False):
    """Discover locally installed Ollama models over loopback with a short TTL cache."""
    now = time.monotonic()
    if not force and now - _OLLAMA_CACHE['ts'] < 5.0:
        return list(_OLLAMA_CACHE['rows'])
    rows = []
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(endpoint.rstrip('/') + '/api/tags', method='GET')
        with opener.open(req, timeout=0.6) as resp:
            data = json.loads(resp.read(262144).decode('utf-8', 'replace'))
        items = data.get('models') if isinstance(data, dict) else None
    except Exception:
        items = None
    scored = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        model_id = item.get('name') or item.get('model')
        if not isinstance(model_id, str) or not _MODEL.fullmatch(model_id):
            continue
        size = item.get('size') if isinstance(item.get('size'), (int, float)) else 0
        level = 'Frontier' if size >= 8_000_000_000 else ('Workhorse' if size >= 4_000_000_000 else 'Fast')
        base = model_id[:-7] if model_id.endswith(':latest') else model_id
        pretty = base.replace(':', ' ').replace('-', ' ').strip()
        row = _row(model_id, f'{pretty} (Local)', level, ())
        if row:
            scored.append((-size, model_id, row))
    scored.sort(key=lambda pair: (pair[0], pair[1]))
    rows = [row for _, _, row in scored]
    _OLLAMA_CACHE['ts'] = now
    _OLLAMA_CACHE['rows'] = rows
    return list(rows)


def catalog(data_dir):
    root = Path(data_dir)
    return {
        'compatible': ollama_models(),
        'codex': codex_models(root / 'codex-home' / 'models_cache.json'),
        'grok': _static('grok'),
        'openai': _static('openai'),
        'anthropic': _static('anthropic'),
        'gemini': _static('gemini'),
        'deepseek': _static('deepseek'),
    }
