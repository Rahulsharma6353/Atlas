"""Run Laya's typed action selector in its own installed environment."""
import json
import sys
from laya import Router

request = json.load(sys.stdin)
questions = {
    "action": {
        "type": "choice",
        "instructions": "Which Atlas handler should receive this request?",
        "criteria": {
            "pc_task": "The user wants Atlas to change, inspect, or control something on their PC.",
            "memory": "The user wants to find, save, or update a memory note.",
            "chat": "The user asks for an answer or conversation without a PC action.",
        },
    }
}
result = Router().predict({"body": request["text"]}, questions)
json.dump({"action": result["answers"]["action"]["choice"],
           "routing": result.get("routing")}, sys.stdout, default=str)
