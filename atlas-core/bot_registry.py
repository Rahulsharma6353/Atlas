"""Load bot identities from an explicitly selected governance registry."""

from dataclasses import dataclass
import json
from pathlib import Path
import re


@dataclass(frozen=True)
class BotDefinition:
    id: str
    name: str
    manager: str | None
    role: str
    responsibilities: tuple[str, ...]
    instructions: str = ''
    revision: int = 0


def load_registry(path: Path) -> dict[str, BotDefinition]:
    registry = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(registry, dict) or registry.get('main_manager') != 'atlas':
        raise ValueError('Atlas must be the main manager')
    agents = registry.get('agents')
    if not isinstance(agents, list) or not agents:
        raise ValueError('Registry must contain agents')
    bots = {}
    for agent in agents:
        if not isinstance(agent, dict):
            raise ValueError('Agent definition must be an object')
        bot_id = agent.get('id')
        if not isinstance(bot_id, str) or not re.fullmatch(r'[a-z][a-z0-9-]*', bot_id) or bot_id in bots:
            raise ValueError('Agent IDs must be unique lowercase identifiers')
        for field in ('name', 'role'):
            if not isinstance(agent.get(field), str) or not agent[field].strip():
                raise ValueError(f'Agent {bot_id} requires {field}')
        responsibilities = agent.get('responsibilities')
        if not isinstance(responsibilities, list) or any(not isinstance(item, str) or not item.strip() for item in responsibilities):
            raise ValueError('Responsibilities must be a list of strings')
        if 'manager' not in agent:
            raise ValueError('Agent requires an explicit manager')
        if bot_id == 'atlas':
            if agent['manager'] is not None or agent['role'] != 'main_manager':
                raise ValueError('Atlas must be the sole root main manager')
        elif agent['manager'] != 'atlas' or agent['role'] == 'main_manager':
            raise ValueError('Other bots must be managed by Atlas')
        bots[bot_id] = BotDefinition(bot_id, agent['name'], agent['manager'], agent['role'], tuple(responsibilities))
    if 'atlas' not in bots:
        raise ValueError('Atlas is missing')
    return bots
