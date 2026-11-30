"""Transport-neutral inference values. Importing this module performs no I/O."""
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Literal, Mapping, Any


@dataclass(frozen=True)
class ProviderSnapshot:
    revision: int
    mode: Literal['local_only', 'connected']
    provider: str
    model: str
    endpoint: str | None


@dataclass(frozen=True)
class InferenceRequest:
    purpose: Literal['plan', 'teaching', 'reply', 'skill_draft']
    system: str
    state: Mapping[str, Any]
    images: tuple[Path, ...]
    deadline: float  # Monotonic time, never wall-clock time.
    cancel: Event


class InferenceError(Exception):
    """Never expose transport text, prompts or credentials in public errors."""
    message = 'Model inference failed.'

    def __init__(self, _detail=None):
        super().__init__(self.message)


class InferenceUnavailable(InferenceError):
    message = 'Model inference is unavailable.'


class InferenceCancelled(InferenceError):
    message = 'Model inference was cancelled.'
