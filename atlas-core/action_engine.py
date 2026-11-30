"""Bounded, observable browser actions for Atlas's own Chrome workspace."""
import re
import secrets
import json
import threading
import time
import uuid
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlparse


def validate_steps(steps):
    if not isinstance(steps, list) or not 1 <= len(steps) <= 8:
        raise ValueError("Give 1 to 8 browser steps")
    clean = []
    for step in steps:
        if not isinstance(step, dict) or step.get("action") not in ("open", "click", "semantic_click", "fill", "press", "read", "select", "check", "wait", "back", "desktop_click", "desktop_fill", "desktop_press", "launch_app", "verify_text", "desktop_verify_text"):
            raise ValueError("Unsupported browser action")
        action = step["action"]
        target = str(step.get("target", ""))[:200].strip()
        value = str(step.get("value", ""))[:1000]
        if action in ("open", "click", "semantic_click", "fill", "press", "select", "check", "wait", "desktop_click", "desktop_fill", "desktop_press") and not target:
            raise ValueError("Browser action needs a target")
        if action == "open":
            parsed = urlparse(target)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise ValueError("Open a valid web address")
        if action in ("press", "desktop_press") and not re.fullmatch(r"(?:Enter|Tab|Escape|Backspace|Arrow(?:Up|Down|Left|Right)|Control\+[A-Z]|Alt\+[A-Z])", target, re.I):
            raise ValueError("Unsupported key")
        if step.get("app") and step["app"] not in APP_COMMANDS:
            raise ValueError("Unsupported workflow app")
        if action == "launch_app" and target not in APP_COMMANDS:
            raise ValueError("Unsupported workflow app")
        clean.append({"action": action, "target": target, "value": value, "app": str(step.get("app", ""))[:80], "state": "pending"})
    return clean


def steps_digest(steps):
    """Internal identity of validated ordered submission; never public evidence."""
    clean = validate_steps(steps)
    fields = [{k: step[k] for k in ('action', 'target', 'value', 'app')} for step in clean]
    return sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class ActionEngine:
    def __init__(self, data_dir, chrome_path, on_finish=None, choose_click=None):
        self.data_dir = Path(data_dir)
        self.chrome_path = Path(chrome_path)
        self.lock = threading.RLock()
        self.task = None
        self.browser = None
        self.context = None
        self.page = None
        self.on_finish = on_finish
        self.choose_click = choose_click
        self.ready = threading.Event()
        self.worker = None
        self.demo = None
        self.demo_start_requested = False
        self.demo_stop_requested = False
        self.demo_binding_installed = False
        self._ensure_worker()

    def _ensure_worker(self):
        if self.worker and self.worker.is_alive():
            return
        self.worker = threading.Thread(target=self._worker, daemon=True, name="atlas-browser-actions")
        self.worker.start()

    def snapshot(self):
        with self.lock:
            if not self.task:
                return {"state": "idle", "steps": []}
            result = {key: value for key, value in self.task.items() if key not in ("cancel", "approval")}
            result["steps"] = [{key: value for key, value in step.items() if key != "value"}
                               for step in self.task["steps"]]
            for step in self.task["steps"]:
                if step["action"] in ("fill", "desktop_fill") and step.get("value"):
                    result["request"] = result["request"].replace(step["value"], "[private text]")
            return result

    def execution_evidence(self, expected_job_id):
        """Trusted internal observation, bound under the job ownership lock."""
        with self.lock:
            if not self.task or self.task['id'] != expected_job_id:
                raise RuntimeError('Owned engine job is no longer observable')
            observed = self.snapshot()
            return dict(job_id=observed['id'], state=observed['state'],
                        steps_digest=steps_digest(self.task['steps']), steps=observed['steps'])

    def submit(self, request, steps, source="chat"):
        clean = validate_steps(steps)
        with self.lock:
            self._ensure_worker()
            if self.demo and self.demo["state"] in ("starting", "recording"):
                raise RuntimeError("Stop the demonstration before running a task")
            if self.task and self.task["state"] in ("queued", "running", "awaiting_approval"):
                raise RuntimeError("Finish or stop the current browser task first")
            task = {"id": uuid.uuid4().hex[:12], "request": request[:500], "state": "queued",
                    "steps": clean, "result": "", "source": source, "updated_at": time.time(), "cancel": threading.Event()}
            self.task = task
        self.ready.set()
        return self.snapshot()

    def _worker(self):
        while True:
            self.ready.wait(0.2)
            self.ready.clear()
            with self.lock:
                start_demo = self.demo_start_requested
                stop_demo = self.demo_stop_requested
                self.demo_start_requested = False
                self.demo_stop_requested = False
                task = self.task if self.task and self.task["state"] == "queued" else None
            if start_demo:
                self._start_demo()
            if self.demo and self.demo["state"] == "recording":
                try:
                    self.page.wait_for_timeout(200)
                except Exception as exc:
                    with self.lock:
                        self.demo["state"] = "failed"
                        self.demo["error"] = str(exc)[:300]
            if stop_demo and self.demo and self.demo["state"] == "recording":
                with self.lock:
                    self.demo["state"] = "draft"
            if task:
                self._run(task)

    def demo_snapshot(self):
        with self.lock:
            if not self.demo:
                return {"state": "idle", "steps": []}
            return {"state": self.demo["state"], "steps": [dict(item) for item in self.demo["steps"]],
                    "error": self.demo.get("error", "")}

    def start_demo(self):
        with self.lock:
            if self.task and self.task["state"] in ("queued", "running", "awaiting_approval"):
                raise RuntimeError("Finish or stop the current task first")
            if self.demo and self.demo["state"] in ("starting", "recording"):
                raise RuntimeError("A demonstration is already recording")
            self.demo = {"state": "starting", "steps": []}
            self.demo_start_requested = True
            self._ensure_worker()
        self.ready.set()
        return self.demo_snapshot()

    def stop_demo(self):
        with self.lock:
            if not self.demo or self.demo["state"] not in ("starting", "recording"):
                raise RuntimeError("No demonstration is recording")
            self.demo_stop_requested = True
        self.ready.set()
        return self.demo_snapshot()

    def discard_demo(self):
        with self.lock:
            if self.demo and self.demo["state"] in ("starting", "recording"):
                raise RuntimeError("Finish the demonstration before discarding it")
            self.demo = None
            return {"state": "idle", "steps": []}

    def _record_demo(self, action, target):
        with self.lock:
            if not self.demo or self.demo["state"] != "recording" or len(self.demo["steps"]) >= 8:
                return
            if action == "open":
                parsed = urlparse(target)
                if parsed.scheme not in ("http", "https") or not parsed.netloc:
                    return
                try:
                    self._check_site(target)
                except RuntimeError:
                    return
            if action == "click" and not target.strip():
                return
            step = {"action": action, "target": target[:200]}
            if not self.demo["steps"] or self.demo["steps"][-1] != step:
                self.demo["steps"].append(step)

    def _start_demo(self):
        try:
            page = self._page()
            if not self.demo_binding_installed:
                page.expose_binding("__atlas_demo_click", lambda source, label: self._record_demo("click", str(label)))
                script = """(() => {
                  if (window.__atlasDemoInstalled) return;
                  window.__atlasDemoInstalled = true;
                  document.addEventListener('click', event => {
                    const item = event.target.closest('button,a,[role="button"],input[type="submit"]');
                    if (!item) return;
                    const label = (item.getAttribute('aria-label') || item.innerText || item.value || item.title || '').trim().slice(0, 200);
                    if (label) window.__atlas_demo_click(label);
                  }, true);
                })()"""
                page.add_init_script(script)
                page.evaluate(script)
                page.on("framenavigated", lambda frame: self._record_demo("open", frame.url) if frame == page.main_frame else None)
                self.demo_binding_installed = True
            with self.lock:
                self.demo["state"] = "recording"
            if page.url.startswith(("http://", "https://")):
                self._record_demo("open", page.url)
        except Exception as exc:
            with self.lock:
                self.demo["state"] = "failed"
                self.demo["error"] = str(exc)[:300]

    def stop(self, expected_job_id=None):
        with self.lock:
            if expected_job_id is not None and (not self.task or self.task['id'] != expected_job_id):
                return self.snapshot()
            if self.task and self.task["state"] in ("queued", "running", "awaiting_approval"):
                self.task["cancel"].set()
                self.task["result"] = "Stop requested"
                self.task["updated_at"] = time.time()
            return self.snapshot()

    def approve(self, code):
        with self.lock:
            task = self.task
            if not task or task["state"] != "awaiting_approval" or task.get("approval_code") != code:
                raise ValueError("No matching pending task approval")
            task["approval_code"] = ""
            task["approval"].set()
            return self.snapshot()

    def _run(self, task):
        self.workflow_window = None
        try:
            with self.lock:
                task["state"] = "running"
                task["updated_at"] = time.time()
            for step in task["steps"]:
                if task["cancel"].is_set():
                    break
                if (step["action"] in ("click", "desktop_click") and
                        re.search(r"\b(?:delete|remove|pay|purchase|buy|transfer|send|publish|post|share|confirm|place order|submit order)\b", step["target"], re.I)):
                    code = f"{secrets.randbelow(1_000_000):06d}"
                    with self.lock:
                        task["state"] = "awaiting_approval"
                        task["approval_code"] = code
                        task["approval"] = threading.Event()
                        step["state"] = "awaiting_approval"
                        task["updated_at"] = time.time()
                    deadline = time.monotonic() + 120
                    while time.monotonic() < deadline and not task["cancel"].is_set() and not task["approval"].wait(0.2):
                        pass
                    if task["cancel"].is_set():
                        break
                    if not task["approval"].is_set():
                        raise RuntimeError("Approval expired")
                    with self.lock:
                        task["state"] = "running"
                        task["approval_code"] = ""
                with self.lock:
                    step["state"] = "running"
                    task["updated_at"] = time.time()
                settings = self._settings()
                if not settings.get("system_control_enabled", True):
                    raise RuntimeError("System control is disabled in Settings")
                if not step["action"].startswith("desktop_") and step["action"] != "launch_app" and not settings.get("browser_launch_enabled", True):
                    raise RuntimeError("Browser control is disabled in Settings")
                result = self._execute(step)
                verified = step["action"] in ("open", "fill", "check", "select", "wait", "verify_text", "desktop_fill", "desktop_verify_text", "launch_app", "read")
                with self.lock:
                    step["state"] = "done"
                    step["result"] = result[:500]
                    step["verification"] = "verified" if verified else "dispatched"
                    task["updated_at"] = time.time()
            with self.lock:
                task["state"] = "stopped" if task["cancel"].is_set() else "completed"
                task["result"] = "Stopped" if task["cancel"].is_set() else (task["steps"][-1].get("result") or "Task completed")
                task["result"] += " | " + str(sum(s.get("verification") == "verified" for s in task["steps"])) + "/" + str(len(task["steps"])) + " steps verified; dispatched clicks/keys require an outcome check"
                task["updated_at"] = time.time()
        except Exception as exc:
            with self.lock:
                step["state"] = "failed" if "step" in locals() else "pending"
                task["state"] = "failed"
                for pending in task["steps"]:
                    if pending["state"] == "pending":
                        pending["state"] = "skipped"
                task["result"] = str(exc)[:500]
                task["updated_at"] = time.time()
        finally:
            with self.lock:
                task.pop("approval", None)
                task.pop("approval_code", None)
            if self.on_finish:
                try:
                    self.on_finish(self.snapshot())
                except Exception:
                    pass

    def _page(self):
        if self.page and not self.page.is_closed():
            return self.page
        from playwright.sync_api import sync_playwright
        if not self.chrome_path.exists():
            raise RuntimeError("Chrome is unavailable")
        if self.context is not None:
            try:
                self.context.close()
            except Exception:
                pass
            self.context = None
        if self.browser is not None:
            try:
                self.browser.stop()
            except Exception:
                pass
            self.browser = None
        self.browser = sync_playwright().start()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.context = self.browser.chromium.launch_persistent_context(
            str(self.data_dir / "atlas-browser-profile"), executable_path=str(self.chrome_path),
            headless=False, viewport=None, timeout=15000)
        self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
        self.page.set_default_timeout(8000)
        return self.page

    def _execute(self, step):
        if step["action"] == "launch_app":
            return self._launch_app(step["target"])
        if step["action"].startswith("desktop_"):
            return self._desktop(step)
        page = self._page()
        action, target = step["action"], step["target"]
        self._check_site(target if action == "open" else page.url)
        if action == "open":
            response = page.goto(target, wait_until="domcontentloaded", timeout=20000)
            self._check_site(page.url)
            if response and response.status >= 400:
                raise RuntimeError("Page returned HTTP " + str(response.status))
            if not page.url.startswith(("http://", "https://")):
                raise RuntimeError("Browser did not reach a web page")
            return "Opened " + page.title()[:100]
        if action == "click":
            page.get_by_role("button", name=target, exact=True).or_(
                page.get_by_role("link", name=target, exact=True)).or_(
                page.get_by_text(target, exact=True)).first.click()
            return "Clicked " + target
        if action == "semantic_click":
            return self._semantic_click(page, target)
        if action == "fill":
            field = page.get_by_label(target, exact=True).or_(page.get_by_placeholder(target, exact=True)).first
            field.fill(step["value"])
            if field.input_value() != step["value"]:
                raise RuntimeError("Text field verification failed")
            return "Filled " + target
        if action == "press":
            page.keyboard.press(target)
            return "Pressed " + target
        if action == "select":
            field = page.get_by_label(target, exact=True)
            field.select_option(label=step["value"])
            if field.locator("option:checked").inner_text() != step["value"]:
                raise RuntimeError("Selection verification failed")
            return "Selected " + step["value"] + " in " + target
        if action == "check":
            field = page.get_by_role("checkbox", name=target, exact=True)
            field.check()
            if not field.is_checked():
                raise RuntimeError("Checkbox verification failed")
            return "Checked " + target
        if action in ("wait", "verify_text"):
            page.get_by_text(target, exact=True).first.wait_for(state="visible", timeout=8000)
            return "Found " + target
        if action == "back":
            page.go_back(wait_until="domcontentloaded", timeout=15000)
            return "Went back to " + page.url[:100]
        return page.locator("body").inner_text(timeout=8000)[:500]

    def _semantic_click(self, page, goal):
        locator = page.locator("button, a, [role='button']")
        candidates = []
        for index in range(min(locator.count(), 100)):
            item = locator.nth(index)
            if not item.is_visible() or not item.is_enabled():
                continue
            label = (item.get_attribute("aria-label") or item.inner_text(timeout=2000) or
                     item.get_attribute("title") or "").strip()[:100]
            if label:
                candidates.append({"index": index, "label": label})
            if len(candidates) >= 30:
                break
        if not candidates:
            raise RuntimeError("No named controls are visible on this page")
        exact = [item for item in candidates if item["label"].casefold() == goal.casefold()]
        choice = exact[0] if len(exact) == 1 else self.choose_click(goal, page.title(), candidates) if self.choose_click else None
        if not choice or choice not in candidates:
            raise RuntimeError("I could not confidently identify that control")
        if re.search(r"\b(?:delete|remove|pay|purchase|buy|transfer|send|publish|post|share|confirm)\b", choice["label"], re.I):
            raise RuntimeError("Use an explicit click command for this sensitive control so Atlas can request approval")
        locator.nth(choice["index"]).click()
        return "Clicked " + choice["label"]

    def _settings(self):
        try:
            return json.loads((self.data_dir / "settings.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _check_site(self, url):
        domains = [item.strip().lower() for item in re.split(r"[,\n]", self._settings().get("allowed_sites", "")) if item.strip()]
        if not domains:
            return
        host = (urlparse(url).hostname or "").lower()
        if not any(host == domain or host.endswith("." + domain) for domain in domains):
            raise RuntimeError("This site is outside the Browser control list in Settings")

    def _launch_app(self, name):
        import subprocess
        from pywinauto import Desktop
        import psutil
        import win32process
        if name not in APP_COMMANDS:
            raise ValueError("Supported workflow apps: " + ", ".join(APP_COMMANDS))
        executable = APP_COMMANDS[name]
        apps = [s.strip().lower() for s in re.split(r"[,\n]", self._settings().get("allowed_apps", "")) if s.strip()]
        if apps and executable not in apps:
            raise RuntimeError("This app is outside the System control list in Settings")
        existing_handles = {w.handle for w in Desktop(backend="uia").windows()}
        subprocess.Popen([executable])
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            windows = []
            for window in Desktop(backend="uia").windows():
                try:
                    _, pid = win32process.GetWindowThreadProcessId(window.handle)
                    if window.is_visible() and psutil.Process(pid).name().casefold() == executable.casefold():
                        windows.append(window)
                except Exception:
                    continue
            new_windows = [w for w in windows if w.handle not in existing_handles]
            candidates = new_windows or windows
            if len(candidates) == 1:
                candidates[0].set_focus()
                self.workflow_window = candidates[0].handle
                return "Verified app window: " + candidates[0].window_text()
            if len(candidates) > 1 and time.monotonic() > deadline - 1:
                raise RuntimeError("Multiple " + name + " windows; use active window commands")
            time.sleep(0.15)
        raise RuntimeError("App window did not become available")

    def _desktop(self, step):
        import win32gui
        import win32process
        import psutil
        from pywinauto import Desktop, keyboard
        handle = win32gui.GetForegroundWindow()
        if not handle:
            raise RuntimeError("No active window")
        apps = [item.strip().lower() for item in re.split(r"[,\n]", self._settings().get("allowed_apps", "")) if item.strip()]
        if apps:
            _, pid = win32process.GetWindowThreadProcessId(handle)
            name = psutil.Process(pid).name().lower()
            if name not in apps:
                raise RuntimeError("This app is outside the System control list in Settings")
        window = Desktop(backend="uia").window(handle=handle)
        title = window.window_text()
        if step.get("app"):
            _, pid = win32process.GetWindowThreadProcessId(handle)
            if psutil.Process(pid).name().casefold() != APP_COMMANDS[step["app"]].casefold():
                raise RuntimeError("Expected " + step["app"] + "; active window changed")
        if step["action"] == "desktop_verify_text":
            if not any(item.is_visible() and step["target"].casefold() in item.window_text().casefold() for item in [window] + window.descendants()):
                raise RuntimeError("Expected text is not visible in the app")
            return "Verified visible text: " + step["target"]
        if win32gui.GetForegroundWindow() != handle:
            raise RuntimeError("Active window changed; task stopped before acting")
        if step["action"] == "desktop_press":
            mapped = {"Enter": "{ENTER}", "Tab": "{TAB}", "Escape": "{ESC}", "Backspace": "{BACKSPACE}",
                      "ArrowUp": "{UP}", "ArrowDown": "{DOWN}", "ArrowLeft": "{LEFT}", "ArrowRight": "{RIGHT}"}
            key = step["target"]
            sequence = next((value for name, value in mapped.items() if name.casefold() == key.casefold()), None)
            if sequence is None:
                sequence = ("^" if key.casefold().startswith("control+") else "%") + key[-1].lower()
            keyboard.send_keys(sequence)
            return "Pressed " + key + " in " + title
        controls = [item for item in window.descendants() if item.window_text().strip().casefold() == step["target"].casefold()]
        controls = [item for item in controls if item.is_visible() and item.is_enabled()]
        if len(controls) != 1:
            raise RuntimeError("Found " + str(len(controls)) + " visible controls named '" + step["target"] + "' in " + title)
        control = controls[0]
        if step["action"] == "desktop_click":
            control.click_input()
            return "Clicked " + step["target"] + " in " + title
        if control.element_info.control_type != "Edit":
            raise RuntimeError("The named control is not a text field")
        control.set_edit_text(step["value"])
        if control.get_value() != step["value"]:
            raise RuntimeError("Desktop text field verification failed")
        return "Filled " + step["target"] + " in " + title


def parse_browser_request(message, url_for_message):
    """Only explicit, literal browser instructions become actions."""
    text = re.sub(r"^\s*(?:atlas[\s,:-]*)?(?:please\s+)?", "", message, flags=re.I).strip()
    browser_context = bool(re.search(r"\s+in\s+(?:the\s+)?browser\s*[.!?]?$", text, re.I))
    text = re.sub(r"\s+in\s+(?:the\s+)?browser\s*[.!?]?$", "", text, flags=re.I)
    parts = re.split(r"\s+(?:then|and then)\s+", text, flags=re.I)
    steps = []
    for part in parts:
        part = part.strip(" .!?")
        address = url_for_message(part)
        if address:
            steps.append({"action": "open", "target": address})
            continue
        click = re.fullmatch(r"click\s+(?:the\s+)?(?:button\s+|link\s+)?[\"']?(.+?)[\"']?", part, re.I)
        semantic = re.fullmatch(r"(?:click|find and open)\s+(?:the\s+)?(?:button|control|option|link)\s+(?:to|for)\s+(.+)", part, re.I)
        fill = re.fullmatch(r"(?:type|enter|fill)\s+[\"']?(.+?)[\"']?\s+(?:in|into)\s+(?:the\s+)?[\"']?(.+?)[\"']?", part, re.I)
        press = re.fullmatch(r"press\s+(Enter|Tab|Escape|Backspace|Arrow(?:Up|Down|Left|Right)|Control\+[A-Z]|Alt\+[A-Z])", part, re.I)
        select = re.fullmatch(r"select\s+(.+?)\s+in\s+(.+)", part, re.I)
        check = re.fullmatch(r"check\s+(?:the\s+)?(.+)", part, re.I)
        wait = re.fullmatch(r"wait\s+for\s+(.+)", part, re.I)
        if semantic:
            steps.append({"action": "semantic_click", "target": semantic.group(1).strip(" \"'")})
        elif click:
            steps.append({"action": "click", "target": click.group(1).strip(" \"'")})
        elif fill:
            steps.append({"action": "fill", "target": fill.group(2).strip(" \"'"), "value": fill.group(1).strip(" \"'")})
        elif press:
            steps.append({"action": "press", "target": press.group(1)})
        elif select:
            steps.append({"action": "select", "target": select.group(2).strip(" \"'"), "value": select.group(1).strip(" \"'")})
        elif check:
            steps.append({"action": "check", "target": check.group(1).strip(" \"'")})
        elif wait:
            steps.append({"action": "wait", "target": wait.group(1).strip(" \"'")})
        elif re.fullmatch(r"(?:go\s+)?back", part, re.I):
            steps.append({"action": "back", "target": ""})
        elif re.fullmatch(r"(?:read|summarize)\s+(?:this\s+)?page", part, re.I):
            steps.append({"action": "read", "target": ""})
        else:
            return None
    return steps if steps and any(step["action"] != "open" for step in steps) and (browser_context or any(step["action"] == "open" for step in steps)) else None


def parse_desktop_request(message):
    text = re.sub(r"^\s*(?:atlas[\s,:-]*)?(?:please\s+)?", "", message, flags=re.I).strip(" .!?")
    click = re.fullmatch(r"click\s+(?:the\s+)?(.+?)\s+in\s+(?:the\s+)?active\s+window", text, re.I)
    fill = re.fullmatch(r"(?:type|enter|fill)\s+(.+?)\s+into\s+(.+?)\s+in\s+(?:the\s+)?active\s+window", text, re.I)
    press = re.fullmatch(r"press\s+(Enter|Tab|Escape|Backspace|Arrow(?:Up|Down|Left|Right)|Control\+[A-Z]|Alt\+[A-Z])\s+in\s+(?:the\s+)?active\s+window", text, re.I)
    if click:
        return [{"action": "desktop_click", "target": click.group(1).strip(" \"'")}]
    if fill:
        return [{"action": "desktop_fill", "target": fill.group(2).strip(" \"'"), "value": fill.group(1).strip(" \"'")}]
    if press:
        return [{"action": "desktop_press", "target": press.group(1)}]
    return None


APP_COMMANDS = {
    "notepad": "notepad.exe",
    "calc": "calc.exe",
    "calculator": "calc.exe",
    "explorer": "explorer.exe",
    "paint": "mspaint.exe",
    "mspaint": "mspaint.exe",
    "cmd": "cmd.exe",
    "terminal": "wt.exe",
    "taskmgr": "taskmgr.exe",
    "code": "code.cmd",
    "vscode": "code.cmd",
    "obsidian": "Obsidian.exe",
    "chrome": "chrome.exe"
}


def parse_workflow_request(message, url_for_message):
    """Explicit app boundaries and postconditions; no model-generated code."""
    text = re.sub(r"^\s*(?:atlas[\s,:-]*)?(?:please\s+)?", "", message, flags=re.I)
    parts = re.split(r"\s+(?:and then|then)\s+", text, flags=re.I)
    if len(parts) < 2:
        return None
    steps, app = [], ""
    app_pattern = "|".join(re.escape(k) for k in APP_COMMANDS.keys())
    for part in parts:
        part = part.strip(" .!?")
        launch = re.fullmatch(rf"(?:open|launch|switch to)\s+({app_pattern})", part, re.I)
        verify = re.fullmatch(r"verify\s+(?:text\s+)?(.+?)\s+in\s+(browser|notepad|active window)", part, re.I)
        if launch:
            app = launch.group(1).lower()
            steps.append({"action": "launch_app", "target": app})
            continue
        if verify:
            destination = verify.group(2).lower()
            steps.append({"action": "verify_text" if destination == "browser" else "desktop_verify_text",
                          "target": verify.group(1).strip("\"'"), "app": "notepad" if destination == "notepad" else ""})
            continue
        explicit_app = re.search(r"\s+in\s+notepad$", part, re.I)
        desktop = parse_desktop_request(re.sub(r"\s+in\s+notepad$", " in active window", part, flags=re.I))
        if not desktop and app:
            desktop = parse_desktop_request(part + " in active window")
        if desktop:
            for step in desktop:
                step["app"] = "notepad" if explicit_app else app
            steps.extend(desktop)
            continue
        browser = parse_browser_request(part + " in browser", url_for_message)
        address = url_for_message(part)
        if browser:
            steps.extend(browser)
            app = ""
        elif address:
            steps.append({"action": "open", "target": address})
            app = ""
        else:
            return None
    return steps
