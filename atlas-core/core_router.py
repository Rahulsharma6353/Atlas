"""Trusted local routing values; no transport, persistence or execution."""
from copy import deepcopy
from dataclasses import dataclass
import re
from urllib.parse import urlsplit


@dataclass(frozen=True)
class TurnDecision:
    plan: dict | None
    teaching: dict | None
    origin: str
    provider_snapshot: object
    skill_snapshot: object
    skill_proposal: dict | None = None

    def __post_init__(self):
        if self.origin not in ('core', 'provider'):
            raise ValueError('Invalid internal turn origin')
        if sum(value is not None for value in (self.plan, self.teaching, self.skill_proposal)) != 1:
            raise ValueError('A turn requires exactly one proposal')
        for name in ('plan', 'teaching', 'skill_snapshot', 'skill_proposal'):
            object.__setattr__(self, name, deepcopy(getattr(self, name)))
        if isinstance(self.provider_snapshot, dict):
            object.__setattr__(self, 'provider_snapshot', deepcopy(self.provider_snapshot))

    @property
    def deterministic(self):
        """Internal dispatch seam: never permission or approval authority."""
        return self.origin == 'core'


def reply(answer):
    return {'kind': 'reply', 'answer': answer, 'steps': [], 'command': '', 'memory': ''}


APPS = {'notepad', 'calculator', 'explorer', 'file explorer', 'downloads', 'downloads folder'}
SITES = {'youtube', 'canva', 'google', 'gmail', 'github', 'chatgpt', 'google drive',
         'google maps', 'whatsapp web', 'chrome', 'browser'}
SCREEN_QUESTIONS = {
    'how many windows are open', 'how many apps are open', 'list open windows',
    'what windows are open', 'how many tabs are open', 'count open tabs',
    'how many monitors are connected', 'how many screens are connected',
    "what's in the active window", 'what is in the active window',
    'describe the active window', 'list controls in the active window',
    'see my screen', 'show my screen', 'can you see my screen',
}


def literal_launch(text):
    text = re.sub(r'^(?:hey\s+)?atlas[\s,:-]*', '', str(text or '').strip(), flags=re.I)
    text = re.sub(r'^(?:please|can you|could you|would you|will you|kindly)[\s,:-]+', '', text, flags=re.I)
    text = re.sub(r'^please[\s,:-]+', '', text, flags=re.I).strip().strip(' ,.;:!?')
    match = re.fullmatch(r'(open|launch|start|visit|go to|browse to)[\s,:-]+(.+)', text, re.I)
    if not match: return None
    verb, target = match.groups()
    target = target.strip().strip(' ,.;:!?')
    lower = target.casefold()
    if lower in APPS and verb.casefold() in ('open', 'launch', 'start'):
        return ('app', 'open ' + ('downloads folder' if lower == 'downloads' else lower))
    if lower in SITES:
        return ('browser', 'open ' + lower)
    if len(target) > 490 or re.search(r'[\s"\x27;|&`<>\\]|\$\(', target): return None
    if not target.casefold().startswith(('http://', 'https://')):
        if not re.fullmatch(r'(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d{1,5})?(?:/[^\s]*)?', target, re.I): return None
        target = 'https://' + target
    try:
        parsed = urlsplit(target)
        if not parsed.hostname or parsed.username is not None or parsed.password is not None or (parsed.port is not None and not 1 <= parsed.port <= 65535):
            return None
    except ValueError:
        return None
    return ('browser', 'open ' + target)
