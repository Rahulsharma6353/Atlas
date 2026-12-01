"""Conversation fallback policy: questions are not executable lessons."""
import re


def clarification(message):
    text = message.casefold().strip(" .!?")
    text = re.sub(r"^(?:please\s+)?(?:can|could|would) you\s+", "", text)
    if re.fullmatch(r"(?:tell me|help me|explain|do this|do that|what about|and then|continue)", text):
        return "What would you like me to " + ("explain?" if text == "explain" else "do?" if text in ("do this", "do that", "continue", "and then") else "help with?")
    if re.fullmatch(r"(?:tell me\s+)?(?:which one|which is better|what one|which one is better)(?:\s+(?:is|to choose))?", text):
        return "Which options are you comparing?"
    return None


def is_information_question(message):
    text = message.casefold().strip()
    return bool(re.match(r"^(?:what|why|how|who|when|where|which|explain|research|tell me|find out|can you (?:tell|explain|describe)|could you (?:tell|explain|describe))\b", text))


_ACTION_IMPERATIVE_RE = re.compile(
    r"^(?:(?:hey|hi|hello|ok|okay|yo|please|kindly|atlas)[\s,.:;!?-]*)*"
    r"(?:(?:can|could|would|will)\s+you(?:\s+(?:please|kindly|just))?[\s,:-]+|please[\s,:-]+|kindly[\s,:-]+)*"
    r"(?:click|double[\s-]?click|right[\s-]?click|tap|select|choose|pick|open|launch|start|play|pause|resume|stop|"
    r"search|find|scroll|type|press|drag|switch|focus|close|minimize|maximize|resize|go\s+to|visit|browse|navigate|"
    r"make\s+it|change\s+the|remove\s+the|fix\s+the|turn\s+(?:on|off)|mute|unmute)\b",
    re.I,
)


def is_action_request(message):
    """Return True when the user is asking Atlas to perform an action/UI operation rather than recall memory."""
    raw = str(message or "").strip()
    if not raw or is_information_question(raw):
        return False
    if raw.casefold().startswith(("remember:", "learn:", "train:", "feed:", "search memory:", "set instructions:")):
        return False
    return bool(_ACTION_IMPERATIVE_RE.match(raw))


def unsupported_action_reply(message):
    if re.search(r"\b(?:click|tap|select|type|press|scroll|drag|switch|close|resize|play)\b", message, re.I):
        return "I couldn't match that request to an active browser or desktop target. Make sure the target page or app is open, or name the exact site/control. Nothing was changed."
    return "I couldn't match that request to an available action. Give the target and the first step, or say 'teach task: [task]' for a draft procedure. Nothing was changed."
