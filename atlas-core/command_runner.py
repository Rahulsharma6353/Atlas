"""Atlas native command runner: classify, run PowerShell hidden, log, summarize.

Pure stdlib. SAFE read-only commands run immediately; RISKY ones must be approved
through Atlas's existing approval-code flow; a small BLOCKED set never runs. Every
run is appended to data/command-log.jsonl. Nothing here opens a console window.
"""
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ATLAS_DIR = ROOT.parent
LOG_FILE = ROOT / "data" / "command-log.jsonl"
LOG_LOCK = threading.Lock()

MAX_OUTPUT = 8192          # chars of combined stdout/stderr kept
DEFAULT_TIMEOUT = 60
MAX_TIMEOUT = 300

SAFE, RISKY, BLOCKED = "safe", "risky", "blocked"

# ---------------------------------------------------------------- classification
_BLOCKED = [
    (r"\bformat(?!-)\b[^|;&]*\b[cC]:", "formatting the system drive"),
    (r"\bformat-volume\b[^|;&]*-driveletter\s+c\b", "formatting the system drive"),
    (r"\b(?:remove-item|ri|rm|del|erase|rd|rmdir)\b[^|;&]*(?:c:\\windows|\$env:systemroot|\$env:windir|%systemroot%|%windir%)", "deleting the Windows directory"),
    (r"\b(?:remove-item|ri|rm|del|erase|rd|rmdir)\b[^|;&]*(?:c:\\users\\?\s*$|c:\\users\\\*|c:\\users\\[^\\\s/]+\\?(?=\s|$)|\$env:userprofile)", "deleting the whole user profile"),
    (r"\bset-mppreference\b[^|;&]*-disable\w*\s*\$?true", "disabling Microsoft Defender"),
    (r"-disablerealtimemonitoring\s*\$?true", "disabling Microsoft Defender"),
    (r"\b(?:stop-service|set-service|sc(?:\.exe)?\s+(?:stop|delete|config))\b[^|;&]*windefend", "disabling Microsoft Defender"),
    (r"\bset-netfirewallprofile\b[^|;&]*-enabled\s+(?:false|\$false)", "disabling the firewall"),
    (r"\bnetsh\b[^|;&]*(?:advfirewall\s+set\s+\w+\s+state\s+off|firewall\s+set\s+opmode\s+disable)", "disabling the firewall"),
    (r"\bmimikatz\b|\bsekurlsa\b|\binvoke-mimikatz\b", "credential dumping"),
    (r"\breg\b[^|;&]*save[^|;&]*hklm\\sam", "credential dumping"),
    (r"\bntds\.dit\b|comsvcs\.dll[^|;&]*minidump|\blsass\b[^|;&]*(?:dump|minidump)", "credential dumping"),
]

_RISKY = [
    r"\b(?:remove-item|ri|rm|del|erase|rd|rmdir|clear-content|clear-item)\b",
    r"\bformat(?!-)\b", r"\bdiskpart\b", r"\bformat-volume\b", r"\bclear-disk\b", r"\binitialize-disk\b",
    r"\b(?:new|set|remove|resize)-partition\b",
    r"\breg\b\s+(?:add|delete|import|load|unload)", r"\b(?:new|set|remove|clear)-item(?:property)?\b[^|;&]*hk(?:lm|cu|cr|u):",
    r"\b(?:set|new|remove)-itemproperty\b", r"\bset-itemproperty\b",
    r"\b(?:stop-process|taskkill|kill)\b", r"\bstart-process\b",
    r"\b(?:stop|start|restart|set|new|remove)-service\b",
    r"\b(?:shutdown|restart-computer|stop-computer|logoff)\b",
    r"\bbcdedit\b", r"\bnetsh\b", r"\b(?:set|new)-netipaddress\b", r"\bset-dnsclientserveraddress\b",
    r"\b(?:disable|enable)-netadapter\b", r"\bset-executionpolicy\b",
    r"\b(?:invoke-expression|iex)\b", r"\b(?:invoke-webrequest|iwr|wget|invoke-restmethod|irm)\b",
    r"\bcurl\b", r"\bstart-bitstransfer\b", r"\bdownloadstring\b|\bdownloadfile\b",
    r"\bschtasks\b", r"\b(?:register|unregister)-scheduledtask\b",
    r"\bmsiexec\b", r"\bwinget\b\s+(?:install|uninstall|upgrade)", r"\bchoco\b\s+(?:install|uninstall|upgrade)",
    r"\bpip\d?\b\s+(?:install|uninstall)", r"\bnpm\b\s+(?:install|uninstall|i)\b",
    r"\b(?:install|uninstall|add|enable|disable)-\w+", r"\badd-windowsfeature\b",
    r"\benable-windowsoptionalfeature\b", r"\bdism\b",
    r"\b(?:new-item|set-content|add-content|out-file|copy-item|move-item|rename-item)\b",
    r"\b(?:mkdir|md|copy|move|ren|rename|xcopy|robocopy|mklink)\b",
    r"\bicacls\b|\btakeown\b|\bcacls\b|\bset-acl\b|\battrib\b",
    r"\bnet\b\s+(?:user|localgroup|accounts)", r"\b(?:new|remove|set|disable|enable)-localuser\b",
    r"\b(?:add|remove)-localgroupmember\b",
    r"\b(?:set|new|remove|clear|disable|enable|register|unregister|reset|rename|move|copy|add|start|stop|restart|install|uninstall|suspend|resume|limit|block)-\w+",
    r"[^>]>>?[^>]|^>", r"\bc:\\windows\b", r"\bprogram files\b", r"\bd:\\atlas\b",
    r"\$env:windir\b|\$env:systemroot\b",
]

_SAFE_TOKEN = re.compile(r"""^(?:
    get-[\w]+ | test-[\w]+ | measure-[\w]+ | select-[\w]+ | sort-[\w]+ | compare-[\w]+ |
    group-[\w]+ | resolve-dnsname | convertto-[\w]+ | convertfrom-[\w]+ |
    where-object | foreach-object | out-string | out-host | out-default |
    write-output | write-host | write-verbose | format-[\w]+ |
    echo | whoami(?:\.exe)? | hostname(?:\.exe)? | systeminfo(?:\.exe)? | tasklist(?:\.exe)? |
    ipconfig(?:\.exe)? | ping(?:\.exe)? | nslookup | arp | netstat(?:\.exe)? | tracert(?:\.exe)? |
    where(?:\.exe)? | ver | vol | date | time | tree | dir | ls | gci | gcm | gm | gp | gl |
    pwd | cat | type | gc
)$""", re.I | re.X)

# no "config": `git config core.fsmonitor <exe>` then `git status` runs that exe
_SAFE_GIT = {"status", "log", "diff", "branch", "show", "remote", "rev-parse",
             "describe", "tag", "shortlog", "blame", "ls-files", "ls-remote", "version"}
_SAFE_METHODS = {"tostring", "trim", "trimstart", "trimend", "split", "replace", "substring", "toupper",
                 "tolower", "contains", "startswith", "endswith", "indexof", "padleft", "padright"}
# inside ( ) / { } a segment may be a value, not a command: $var, [math], number, @{..}, -flag, key='val'/{...}
_EXPRESSION = re.compile(r"^(?:\$(?![A-Za-z_]\w*\s*=)|\[(?:math|int|string|double)\]|\d|@\{|-|\w+\s*=\s*(?:''|\d|\$(?![A-Za-z_]\w*\s*=)|\{))", re.I)
_VERSION_TOOLS = {"python", "py", "python3", "pip", "pip3", "node", "npm", "dotnet", "java",
                  "javac", "go", "rustc", "cargo", "ruby", "perl", "php", "git"}
_KNOWN_EXES = {"ipconfig", "git", "python", "py", "pip", "node", "npm", "ping", "tasklist",
               "systeminfo", "whoami", "hostname", "netstat", "nslookup", "sc", "net", "reg",
               "shutdown", "dism", "winget", "choco", "msiexec", "arp", "tracert", "where",
               "dir", "cmd", "powershell", "pwsh", "del", "copy", "move", "md", "rd", "attrib",
               "icacls", "takeown", "schtasks", "bcdedit", "netsh", "diskpart", "format",
               "robocopy", "xcopy", "tree", "vol", "ver", "set", "get-process", "get-service"}


def _leading_token(segment):
    seg = segment.strip().lstrip("(&@")
    seg = re.sub(r"^\s*(?:sudo|do|then)\s+", "", seg, flags=re.I)
    m = re.match(r"[^\s(|;&]+", seg)
    return (m.group(0) if m else ""), seg


def _segment_safe(segment):
    tok, seg = _leading_token(segment)
    if not tok:
        return True
    low = tok.lower()
    if low == "git":
        parts = seg.split()
        if len(parts) < 2 or parts[1].lower() not in _SAFE_GIT or "--output" in seg.lower() or "--ext-diff" in seg.lower():
            return False
        sub = parts[1].lower()
        rest = [p.lower() for p in parts[2:]]
        if sub in ("branch", "tag") and any(p in ("-d", "-f", "-m", "-c", "--delete", "--force") for p in rest):
            return False
        if sub == "remote" and any(p not in ("-v", "--verbose") for p in rest):
            return False
        return True
    if low in _VERSION_TOOLS:  # exactly `tool --version`; `python -c <code> --version` runs the code
        return bool(re.fullmatch(r"\S+\s+(?:--version|-v|-V|version)", seg.strip()))
    return bool(_SAFE_TOKEN.match(tok))


def _unquote(command):
    """Blank out single-quoted literals; drop double quotes but keep their body ($(...) runs there)."""
    out, quote = [], None
    for ch in command:
        if quote == "'":
            if ch == "'":
                quote = None
                out.append("''")
            continue
        if ch == "'" and quote is None:
            quote = "'"
        elif ch == '"':
            quote = None if quote == '"' else '"'
            out.append(" ")
        else:
            out.append(" " if quote == '"' and ch == "'" else ch)
    return "".join(out)


def _groups(text):
    """Bodies of the top-level ( ) and { } groups in a segment."""
    out, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        if ch in "({":
            depth += 1
            if depth == 1:
                start = i + 1
        elif ch in ")}" and depth:
            depth -= 1
            if not depth:
                out.append(text[start:i])
    return out


def _code_safe(code, nested=False):
    """Every command anywhere in the line, including inside ( ), $( ) and { }, must be read-only."""
    for seg in _split_segments(code):
        s = seg.strip()
        if not s:
            continue
        if s[0] == "." or not (nested and _EXPRESSION.match(s)) and not _segment_safe(s):
            return False
        if not all(_code_safe(g, True) for g in _groups(s)):
            return False
    return True


def _read_only(command):
    if "`" in command:  # escapes can hide quotes from this parser
        return False
    code = _unquote(command)
    low = code.lower()
    if ("&" in low.replace("&&", "")                                         # call operator / background job
            or re.search(r"\$[a-z_]\w*\s*=(?!=)", low)                       # variable assignment ($x = ...)
            or re.search(r"(?<!\[math\])::", low)                            # .NET static calls
            or re.search(r"\[(?!(?:math|int|string|double)\])[a-z_]", low)  # type literals ([wmiclass], ...)
            or re.search(r"\bforeach-object\s+(?!\{|-process\s*\{)", low)  # ForEach-Object <Method>
            or any(m not in _SAFE_METHODS for m in re.findall(r"\.(\w+)\s*\(", low))):
        return False
    return _code_safe(code)


def _split_segments(command):
    """Split on top-level | ; newline && || only (not inside quotes, (), {} or [])."""
    segments, buf, depth = [], [], 0
    quote = None
    i, n = 0, len(command)
    while i < n:
        ch = command[i]
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"":
            quote = ch; buf.append(ch); i += 1; continue
        if ch in "([{":
            depth += 1; buf.append(ch); i += 1; continue
        if ch in ")]}":
            depth = max(0, depth - 1); buf.append(ch); i += 1; continue
        if depth == 0:
            if ch in "|&" and i + 1 < n and command[i + 1] == ch:  # || or &&
                segments.append("".join(buf)); buf = []; i += 2; continue
            if ch in "|;\n":
                segments.append("".join(buf)); buf = []; i += 1; continue
        buf.append(ch); i += 1
    segments.append("".join(buf))
    return segments


def classify(command):
    """Return (risk, reason). Unknown commands default to RISKY."""
    c = (command or "").strip()
    if not c:
        return (BLOCKED, "empty command")
    low = c.lower()
    for pattern, reason in _BLOCKED:
        if re.search(pattern, low):
            return (BLOCKED, reason)
    for pattern in _RISKY:
        if re.search(pattern, low):
            return (RISKY, "changes the system or runs a mutating/unknown command")
    if _read_only(c):
        return (SAFE, "read-only command")
    return (RISKY, "unrecognized command; approval required")


# ---------------------------------------------------------------- execution
def _default_shell():
    return ["powershell", "-NoProfile", "-NonInteractive", "-Command"]


def run_command(command, timeout=DEFAULT_TIMEOUT, cwd=None, max_output=MAX_OUTPUT, shell=None):
    """Run a command hidden and capture capped output. Never opens a window."""
    try:
        timeout = max(1, min(int(timeout), MAX_TIMEOUT))
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT
    shell = shell or _default_shell()
    home = str(Path.home())
    cwd = str(cwd) if cwd else home
    if not os.path.isdir(cwd):
        cwd = home
    args = shell + [command]
    started = time.perf_counter()
    timed_out = False
    try:
        proc = subprocess.run(args, cwd=cwd, text=True, encoding="utf-8", errors="replace",
                              capture_output=True, timeout=timeout,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                              stdin=subprocess.DEVNULL)
        stdout, stderr, code = proc.stdout or "", proc.stderr or "", proc.returncode
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        stdout = (exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""))
        stderr = (exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or ""))
        code = None
    except (OSError, ValueError) as exc:
        stdout, stderr, code = "", str(exc), None
    elapsed = int((time.perf_counter() - started) * 1000)
    combined = (stdout + ("\n" + stderr if stderr.strip() else "")).strip()
    truncated = len(combined) > max_output
    if truncated:
        combined = combined[:max_output].rstrip() + "\n... [output truncated]"
    return {"command": command, "exit_code": code, "timed_out": timed_out, "duration_ms": elapsed,
            "output": combined, "truncated": truncated, "cwd": cwd}


def _log(entry):
    entry = {"at": datetime.now(timezone.utc).isoformat(), **entry}
    try:
        with LOG_LOCK:
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with LOG_FILE.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def summarize(result, voice=False):
    cmd = result["command"]
    if result["timed_out"]:
        text = f"The command timed out after running too long. Ran: {cmd}"
        return text if not voice else f"That command took too long, so I stopped it."
    code = result["exit_code"]
    out = result["output"]
    ok = code == 0
    if voice:
        if not out:
            return "Done." if ok else "The command finished with an error."
        first = out.splitlines()[0][:200]
        lines = len([l for l in out.splitlines() if l.strip()])
        if lines > 1:
            return f"{first} (and {lines - 1} more line{'s' if lines - 1 != 1 else ''})."
        return first
    head = f"Ran: {cmd}"
    if not out:
        return head + (f"\nFinished with no output (exit {code})." if code is not None else "\nFinished with no output.")
    tail = "" if ok or code is None else f"\n(exit code {code})"
    return f"{head}\n{out}{tail}"


def run_and_log(command, *, source="chat", approved=False, timeout=DEFAULT_TIMEOUT, cwd=None, shell=None):
    """Classify then run (or refuse). Returns a dict with a plain-English summary."""
    risk, reason = classify(command)
    voice = source == "voice"
    if risk == BLOCKED:
        _log({"command": command, "risk": risk, "reason": reason, "source": source,
              "approved": approved, "executed": False})
        return {"risk": risk, "executed": False, "exit_code": None,
                "summary": f"I won't run that command because it involves {reason}. That action is blocked for safety."}
    if risk == RISKY and not approved:
        _log({"command": command, "risk": risk, "reason": reason, "source": source,
              "approved": False, "executed": False})
        return {"risk": risk, "executed": False, "exit_code": None,
                "summary": "That command can change the system, so it needs approval before it runs."}
    result = run_command(command, timeout=timeout, cwd=cwd, shell=shell)
    _log({"command": command, "risk": risk, "source": source, "approved": approved, "executed": True,
          "exit_code": result["exit_code"], "timed_out": result["timed_out"],
          "duration_ms": result["duration_ms"], "output_chars": len(result["output"]),
          "truncated": result["truncated"]})
    summary = summarize(result, voice=voice)
    return {"risk": risk, "executed": True, "exit_code": result["exit_code"],
            "timed_out": result["timed_out"], "summary": summary, "result": result}


# ---------------------------------------------------------------- triggers / NL
def parse_trigger(text):
    """Extract an explicit command from run/execute/backtick/cmd:/ps: triggers, else None."""
    t = " ".join(str(text or "").strip().split())
    if not t:
        return None
    m = re.fullmatch(r"`([^`]+)`", t)
    if m:
        return m.group(1).strip()
    m = re.match(r"(?:cmd|ps|powershell|shell)\s*:\s*(.+)", t, re.I | re.S)
    if m:
        return m.group(1).strip().strip("`").strip()
    m = re.match(r"(?:run|execute)\s+(?:powershell|ps|cmd|shell|terminal)\s*:\s*(.+)", t, re.I | re.S)
    if m:
        return m.group(1).strip().strip("`").strip()
    m = re.match(r"(?:run|execute)\s+(?:the\s+)?(?:powershell\s+|ps\s+|shell\s+|terminal\s+)?command\s*:?\s*(.+)", t, re.I | re.S)
    if m:
        return m.group(1).strip().strip("`").strip()
    m = re.match(r"(?:run|execute)\s+(.+)", t, re.I | re.S)
    if m:
        cand = m.group(1).strip()
        bt = re.fullmatch(r"`([^`]+)`", cand)
        if bt:
            return bt.group(1).strip()
        if _looks_like_command(cand):
            return cand.strip("`").strip()
    return None


def _looks_like_command(cand):
    cand = cand.strip().strip("`")
    tok, _ = _leading_token(cand)
    low = tok.lower()
    if re.match(r"^[A-Za-z]+-[A-Za-z]", tok):   # Verb-Noun cmdlet
        return True
    return low in _KNOWN_EXES


_APP_STOPWORDS = {"task", "tasks", "demonstration", "listening", "atlas", "talking", "recording",
                  "it", "that", "this", "up", "now", "please", "everything", "all", "down"}


def natural_language_command(text):
    """Map a few common natural-language asks to a concrete command, else None.

    Returns (command, label) or None. The command is still risk-classified by the caller.
    """
    t = " ".join(str(text or "").strip().split())
    low = t.lower().rstrip(".!?")
    if not low or len(low) > 200:
        return None
    if re.match(r"(?:how (?:do|can|should|would) (?:i|we|you)|how to|why|should i)\b", low):
        return None
    if re.search(r"\b(?:what(?:'s| is| are)?|show|tell me|get|find|check)\b", low) and re.search(r"\b(?:my )?ip(?: address| addr)?\b|\bnetwork address\b", low):
        if re.search(r"\b(?:public|external|outside|wan)\b", low):
            return ("(Invoke-RestMethod -Uri 'https://api.ipify.org')", "public IP address")
        return ("Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '169.254.*' -and $_.IPAddress -ne '127.0.0.1' } | Select-Object -ExpandProperty IPAddress",
                "local IP address")
    if re.search(r"\b(?:disk space|free space|storage (?:free|left|space|available)|how much (?:disk|storage|space|room)|drive space|space (?:is )?(?:free|left|available))\b", low):
        return ("Get-Volume | Where-Object { $_.DriveLetter } | Select-Object DriveLetter, @{Name='FreeGB';Expression={[math]::Round($_.SizeRemaining/1GB,1)}}, @{Name='TotalGB';Expression={[math]::Round($_.Size/1GB,1)}} | Format-Table -AutoSize | Out-String",
                "free disk space")
    if re.search(r"\b(?:running|open) (?:apps|applications|programs|processes|tasks)\b|\blist (?:running )?(?:apps|applications|programs|processes)\b|\bwhat(?:'s| is)? running\b", low):
        return ("Get-Process | Where-Object { $_.MainWindowTitle } | Select-Object -ExpandProperty ProcessName | Sort-Object -Unique",
                "running applications")
    m = re.match(r"(?:force[ -]?)?(?:kill|terminate|quit|close)\s+(?:the\s+)?(?:app\s+|application\s+|process\s+|program\s+)?(.+)", low)
    if m:
        name = re.sub(r"\b(?:app|application|process|program|window|now|please)\b", "", m.group(1)).strip()
        name = re.sub(r"\.exe$", "", name).strip().strip("'\"")
        if name and name not in _APP_STOPWORDS and re.fullmatch(r"[A-Za-z0-9][\w .-]{0,40}", name):
            return (f"Stop-Process -Name '{name}' -Force", f"close {name}")
        return None
    if re.search(r"\b(?:computer name|host ?name|name of (?:this|my) (?:pc|computer|machine))\b", low):
        return ("hostname", "computer name")
    if re.search(r"\b(?:system info|systeminfo|os version|windows version|system information|system summary)\b", low):
        return ("systeminfo | Select-Object -First 20 | Out-String", "system information")
    if re.search(r"\buptime\b|how long (?:has|have).*(?:been (?:on|running|up))", low):
        return ("(Get-CimInstance Win32_OperatingSystem).LastBootUpTime", "last boot time")
    return None


CAPABILITY_NOTE = ("Atlas Core can run commands on the PC through a built-in background runner (no console window opens). "
                   "Read-only commands (Get-*, ipconfig, systeminfo, tasklist, ping, Test-*, git status, --version, etc.) run "
                   "immediately. Changes to the system (deleting, installing, stopping processes/services, registry edits, "
                   "shutdown, network config, and other mutating or unknown commands) are classified risky and need the user to "
                   "approve a 6-digit code first. A small set (formatting the system drive, deleting Windows or the whole user "
                   "profile, disabling Defender/firewall, credential dumping) is always blocked. Triggers: 'run <command>', "
                   "'execute <command>', a message in backticks, or a 'cmd:'/'ps:' prefix; common asks like 'what is my IP', "
                   "'how much disk space is free', or 'list running apps' are turned into a command automatically. If such a "
                   "request reaches you, do not say Atlas can't run commands.")
