"""Choose the next signed-in model after the current one hits its limit."""
import time
from threading import Lock

from model_catalog import _LEVELS, catalog

# ponytail: forgotten on process restart; raise the window if a provider limit lasts longer
COOL_S = 15 * 60
_ORDER = ('codex', 'grok', 'openai', 'anthropic', 'gemini', 'deepseek')
_NO_VISION = frozenset(('grok', 'deepseek', 'compatible'))
_lock = Lock()
_cool = {}
_last = None
_seq = 0


def note_limit(provider, model, now=None):
    moment = time.monotonic() if now is None else now
    with _lock:
        _cool[(provider, model)] = moment + COOL_S


def cooled(provider, model, now=None):
    moment = time.monotonic() if now is None else now
    with _lock:
        return _cool.get((provider, model), 0) > moment


def remember_switch(from_provider, from_model, provider, model):
    global _last, _seq
    with _lock:
        _seq += 1
        _last = {'id': _seq, 'from_provider': from_provider, 'from_model': from_model,
                 'provider': provider, 'model': model}
        return dict(_last)


def last_switch():
    with _lock:
        return dict(_last) if _last else None


def _rows(data_dir, configured):
    listed = catalog(data_dir)
    signed = set(configured)
    rows = []
    for provider in _ORDER:
        if provider not in signed:
            continue
        for model in listed.get(provider) or []:
            level = model.get('level')
            if level in _LEVELS and isinstance(model.get('id'), str):
                rows.append((_LEVELS.index(level), provider, model['id']))
    return rows


def pick_next(data_dir, provider, model, configured, *, blocked=(), need_vision=False, now=None):
    """Another signed-in model. A different provider wins until each of those has failed."""
    rows = _rows(data_dir, configured)
    blocked = set(blocked)
    moment = time.monotonic() if now is None else now

    def usable(item):
        _level, item_provider, item_model = item
        if (item_provider, item_model) == (provider, model) or cooled(item_provider, item_model, moment):
            return False
        if need_vision and item_provider in _NO_VISION:
            return False
        return True

    others = [item for item in rows if item[1] != provider and item[1] not in blocked and usable(item)]
    if others:
        current_level = next((level for level, item_provider, item_model in rows
                               if item_provider == provider and item_model == model), 0)
        others.sort(key=lambda item: (abs(item[0] - current_level), item[0]))
        return (others[0][1], others[0][2])
    index = next((n for n, item in enumerate(rows) if item[1] == provider and item[2] == model), -1)
    for item in list(rows[index + 1:]) + list(rows[:max(index, 0)]):
        if usable(item):
            return (item[1], item[2])
    return None
