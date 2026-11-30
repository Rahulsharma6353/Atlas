"""Atlas Computer-Use & PC Operator MCP Server (JSON-RPC 2.0 over stdio).

Exposes Atlas Eyes, native Windows OCR, Set-of-Marks (SoM) grounding, mouse/keyboard/drag,
window management, installed app launcher, and media controls to any MCP-compatible agent.

Run:
  "C:\\Program Files\\Python313\\python.exe" "D:\\Atlas\\atlas-core\\atlas_pc_mcp.py"
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import computer_use
import pc_control

TOOLS = [
    {
        "name": "screen_observe_som",
        "description": "Capture live screen with numbered Set-of-Marks [1..N] badges over UIA controls and Windows OCR text, returning marks with exact (x,y) coordinates and active window info.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "monitor": {"type": "string", "description": "Monitor index ('0' primary or 'all')", "default": "0"},
                "include_ocr": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "screen_ocr",
        "description": "Extract all visible text and exact word/line pixel bounding boxes from the screen using built-in local Windows WinRT OCR.",
        "inputSchema": {
            "type": "object",
            "properties": {"monitor": {"type": "string", "default": "0"}},
        },
    },
    {
        "name": "pc_click_mark",
        "description": "Click or type into a numbered Set-of-Marks [id] badge from screen_observe_som with 100% coordinate accuracy.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mark": {"type": "integer", "description": "1-based mark ID from screen_observe_som"},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
                "double": {"type": "boolean", "default": False},
                "text": {"type": "string", "description": "Optional text to type after clicking the mark"},
                "press_enter": {"type": "boolean", "default": False},
            },
            "required": ["mark"],
        },
    },
    {
        "name": "pc_click_text",
        "description": "Locate visible UI control or OCR text matching `target` on screen and click its exact center.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string"},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
                "double": {"type": "boolean", "default": False},
            },
            "required": ["target"],
        },
    },
    {
        "name": "pc_click_xy",
        "description": "Click or hover at exact global desktop coordinates (x, y).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "right", "middle", "hover"], "default": "left"},
                "double": {"type": "boolean", "default": False},
            },
            "required": ["x", "y"],
        },
    },
    {
        "name": "pc_drag",
        "description": "Smoothly drag and drop from (x1, y1) to (x2, y2).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x1": {"type": "integer"}, "y1": {"type": "integer"},
                "x2": {"type": "integer"}, "y2": {"type": "integer"},
                "button": {"type": "string", "default": "left"},
            },
            "required": ["x1", "y1", "x2", "y2"],
        },
    },
    {
        "name": "pc_scroll",
        "description": "Scroll mouse wheel at (x, y) or current cursor position (negative delta scrolls down).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "delta": {"type": "integer", "default": -360},
            },
        },
    },
    {
        "name": "pc_type",
        "description": "Type or fast-paste Unicode/multiline text into the active input.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "press_enter": {"type": "boolean", "default": False},
            },
            "required": ["text"],
        },
    },
    {
        "name": "pc_hotkey",
        "description": "Send keyboard shortcut or key (e.g. 'ctrl+s', 'alt+tab', 'win+d', 'Enter', 'Escape').",
        "inputSchema": {
            "type": "object",
            "properties": {"keys": {"type": "string"}},
            "required": ["keys"],
        },
    },
    {
        "name": "pc_launch_app",
        "description": "Launch any installed Windows Start-Menu or desktop application by name.",
        "inputSchema": {
            "type": "object",
            "properties": {"app_name": {"type": "string"}},
            "required": ["app_name"],
        },
    },
    {
        "name": "pc_windows",
        "description": "List open desktop windows or focus/maximize/minimize/snap/close a window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "focus", "maximize", "minimize", "restore", "snap_left", "snap_right", "close"], "default": "list"},
                "title": {"type": "string", "default": ""},
            },
        },
    },
    {
        "name": "pc_system_media",
        "description": "Control system volume or media playback ('volume_up', 'volume_down', 'mute', 'play_pause', 'next_track', 'prev_track').",
        "inputSchema": {
            "type": "object",
            "properties": {"action": {"type": "string"}},
            "required": ["action"],
        },
    },
]


def _settings() -> dict:
    try:
        return json.loads((ROOT / "data" / "settings.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def _dispatch_tool(name: str, args: dict) -> dict:
    cfg = _settings()
    if name in ("screen_observe_som", "screen_ocr") and not cfg.get("screen_access_enabled", True):
        raise PermissionError("Screen access is disabled in Atlas Settings.")
    if name.startswith("pc_") and name != "pc_windows" and not cfg.get("system_control_enabled", True):
        raise PermissionError("System control is disabled in Atlas Settings.")

    if name == "screen_observe_som":
        obs = computer_use.observe_screen_som(monitor=args.get("monitor", "0"), include_ocr=bool(args.get("include_ocr", True)))
        return {k: v for k, v in obs.items() if k != "som_image_url"}
    if name == "screen_ocr":
        return computer_use.run_windows_ocr(monitor=args.get("monitor", "0"))
    if name == "pc_click_mark":
        if args.get("text"):
            return computer_use.execute_pc_step({
                "action": "type_mark", "mark": int(args["mark"]),
                "value": str(args["text"]), "press_enter": bool(args.get("press_enter", False)),
            })
        return computer_use.execute_pc_step({
            "action": "click_mark", "mark": int(args["mark"]),
            "button": args.get("button", "left"), "double": bool(args.get("double", False)),
        })
    if name == "pc_click_text":
        return computer_use.execute_pc_step({
            "action": "click_text", "target": str(args["target"]),
            "button": args.get("button", "left"), "double": bool(args.get("double", False)),
        })
    if name == "pc_click_xy":
        btn = args.get("button", "left")
        if btn == "hover":
            return computer_use.execute_pc_step({"action": "hover", "x": int(args["x"]), "y": int(args["y"])})
        return computer_use.execute_pc_step({
            "action": "click", "x": int(args["x"]), "y": int(args["y"]),
            "button": btn, "double": bool(args.get("double", False)),
        })
    if name == "pc_drag":
        return computer_use.execute_pc_step({
            "action": "drag",
            "x1": int(args["x1"]), "y1": int(args["y1"]),
            "x2": int(args["x2"]), "y2": int(args["y2"]),
            "button": args.get("button", "left"),
        })
    if name == "pc_scroll":
        step = {"action": "scroll", "delta": int(args.get("delta", -360))}
        if "x" in args and "y" in args:
            step["x"], step["y"] = int(args["x"]), int(args["y"])
        return computer_use.execute_pc_step(step)
    if name == "pc_type":
        return computer_use.execute_pc_step({
            "action": "type", "value": str(args["text"]),
            "press_enter": bool(args.get("press_enter", False)),
        })
    if name == "pc_hotkey":
        return computer_use.execute_pc_step({"action": "hotkey", "value": str(args["keys"])})
    if name == "pc_launch_app":
        return computer_use.execute_pc_step({"action": "open_app", "target": str(args["app_name"])})
    if name == "pc_windows":
        act = str(args.get("action") or "list").lower()
        title = str(args.get("title") or "")
        if act == "list":
            return {"windows": pc_control.list_open_windows()}
        if not cfg.get("system_control_enabled", True):
            raise PermissionError("System control is disabled in Atlas Settings.")
        if act == "focus":
            msg, ok = pc_control.focus_window(title)
            return {"ok": ok, "message": msg}
        msg, ok = pc_control.control_window(act, title_query=title)
        return {"ok": ok, "message": msg}
    if name == "pc_system_media":
        return computer_use.execute_pc_step({"action": "media", "target": str(args["action"])})
    raise ValueError(f"Unknown tool: {name}")


def handle_rpc(msg: dict) -> dict | None:
    method = msg.get("method")
    req_id = msg.get("id")
    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "atlas-pc-operator", "version": "1.0.0"},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = msg.get("params") or {}
        tname = str(params.get("name") or "")
        targs = params.get("arguments") or {}
        try:
            out = _dispatch_tool(tname, targs)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}], "isError": False},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": str(exc)}], "isError": True},
            }
    if req_id is not None:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return None


def main():
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
            resp = handle_rpc(msg)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
        except Exception as exc:
            err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
            sys.stdout.write(json.dumps(err) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
