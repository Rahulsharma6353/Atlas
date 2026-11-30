"""Explicit human teaching; proposals never establish their own provenance."""

import re


def validate_proposal(proposal):
    if not isinstance(proposal, dict):
        raise ValueError('Invalid teaching proposal')
    kind = proposal.get('kind')
    if kind == 'role_update':
        if set(proposal) != {'kind', 'changes'}:
            raise ValueError('Invalid role proposal fields')
        changes = proposal['changes']
        if not isinstance(changes, dict) or not changes or set(changes) - {'role', 'instructions'}:
            raise ValueError('Teaching can edit only role and instructions')
        for field, value in changes.items():
            if not isinstance(value, str) or not value.strip() or len(value) > (2000 if field == 'role' else 12000):
                raise ValueError('Invalid teaching ' + field)
    elif kind in ('lesson', 'clarify'):
        field = 'text' if kind == 'lesson' else 'question'
        if (set(proposal) != {'kind', field} or not isinstance(proposal[field], str)
                or not proposal[field].strip() or len(proposal[field]) > 6000):
            raise ValueError('Invalid teaching ' + field)
    else:
        raise ValueError('Unknown teaching kind')
    return proposal


def parse_teaching(message: str, bot_id: str, *, provider_snapshot=None, cancel=None, deadline=None, bot_context=None) -> dict | None:
    if not isinstance(message, str) or not message.strip() or len(message) > 6000:
        raise ValueError('Invalid teaching message')
    if not isinstance(bot_id, str) or not re.fullmatch(r'[a-z][a-z0-9-]*', bot_id):
        raise ValueError('Invalid bot ID')
    # This is a conservative candidate gate, not semantic authorization. Only
    # the current human message is extracted, never history, notes or handoffs.
    # Polite prefixes affect only candidate recognition; extraction still gets
    # the exact original human message and can reject questions/hypotheticals.
    candidate_text = re.sub(r'^\s*(?:please\s*,?\s+)?(?:(?:can|could|would) you\s+)?(?:please\s*,?\s+)?', '', message, flags=re.I)
    candidate = re.match(r'(?:remember\b|learn\b|save\s+(?:this|the following)\b|'
                         r'from now on\b|your (?:role|job|instructions)\b|'
                         r'(?:change|update|set|replace)\s+(?:your|my agent[\x27’]s)\s+(?:role|instructions|job)\b|'
                         r'you (?:are|will now|should always|must always)\b|act as\b|be my\b|'
                         r'I want you to (?:remember|learn|be|act|always|never)\b|'
                         r'(?:always|never)\b)', candidate_text, re.I)
    if not candidate:
        return None
    from bot_planner import extract_teaching
    options = {}
    for key, value in (('provider_snapshot', provider_snapshot), ('cancel', cancel),
                       ('deadline', deadline), ('bot_context', bot_context)):
        if value is not None:
            options[key] = value
    proposal = extract_teaching(message, bot_id, **options)
    return None if proposal is None else validate_proposal(proposal)


class AgentTeaching:
    def __init__(self, catalog, memory):
        self.catalog, self.memory = catalog, memory

    def apply_teaching(self, bot_id: str, proposal: dict, *, source: str) -> dict:
        if source != 'user':
            raise ValueError('Only a human chat request may teach an agent')
        validate_proposal(proposal)
        bot = next((b for b in self.catalog.snapshot()['bots'] if b['id'] == bot_id), None)
        if bot is None:
            raise ValueError('Unknown bot')
        kind = proposal['kind']
        result = {'notes': [], 'routing': {'engine': 'llm', 'action': 'teaching'}, 'teaching': kind}
        if kind == 'clarify':
            return dict(result, answer=bot['name'] + ': ' + proposal['question'])
        if kind == 'role_update':
            updated = self.catalog.update(bot_id, proposal['changes'], bot['revision'])
            content = '\n'.join(key + ': ' + value for key, value in proposal['changes'].items())
            return dict(result, answer='Saved for ' + bot['name'] + ':\n' + content, revision=updated['revision'])
        path = self.memory.save_lesson(bot_id, proposal['text'], verified=False)
        return dict(result, answer='Saved lesson for ' + bot['name'] + ': ' + proposal['text'], memory_path=str(path))
