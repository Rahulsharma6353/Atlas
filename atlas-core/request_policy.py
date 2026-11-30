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


def unsupported_action_reply(message):
    if re.search(r"\b(?:click|type|press|scroll|drag|switch|close|resize)\b", message, re.I):
        return "I couldn't match that request to an available computer action. Specify the app and control, or give explicit steps with 'then'. Nothing was changed."
    return "I couldn't match that request to an available action. Give the target and the first step, or say 'teach task: [task]' for a draft procedure. Nothing was changed."
