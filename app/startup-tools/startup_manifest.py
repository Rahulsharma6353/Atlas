"""Conservative Windows shortcut inventory; stdin/stdout JSON avoids preview writes."""
import argparse
import json
import ntpath
import re
import sys

CONSOLE_NAMES = {"powershell.exe", "pwsh.exe", "cmd.exe", "wt.exe", "windowsterminal.exe", "codex.exe"}
TOKENS = re.compile(r'''"([^"\n]*)"|'([^'\n]*)'|([^\s"']+)''')


def _member(path: str, root: str) -> bool:
    path = ntpath.normcase(ntpath.normpath(path))
    if not ntpath.isabs(path) or not ntpath.splitdrive(path)[0]:
        return False
    try:
        return ntpath.commonpath([root, path]) == root
    except ValueError:
        return False


def _tokens(arguments: str) -> list[str]:
    """Read simple quoted argv only; preserve malformed/compound commands."""
    tokens = []
    previous_end = 0
    for match in TOKENS.finditer(arguments):
        gap = arguments[previous_end:match.start()]
        if gap.strip() or (tokens and not gap):
            return []
        tokens.append(next(group for group in match.groups() if group is not None))
        previous_end = match.end()
    return [] if arguments[previous_end:].strip() else tokens


def _invoked_path(console: str, arguments: str) -> str:
    """Select the script/program position, never its output or data arguments.

    A shell's general command language is deliberately not evaluated. Unknown
    switches, encoded commands, nested interpreters and Terminal/Codex working
    directory options cannot establish ownership and need live review.
    """
    tokens = _tokens(arguments)
    index = 0
    if console in {"powershell.exe", "pwsh.exe"}:
        switches = {"-noprofile", "-noninteractive", "-nologo", "-noexit", "-sta", "-mta"}
        valued_switches = {"-windowstyle", "-executionpolicy", "-inputformat", "-outputformat"}
        while index < len(tokens):
            option = tokens[index].lower()
            if option == "-file":
                path = tokens[index + 1] if index + 1 < len(tokens) else ""
                return path if ntpath.splitext(path)[1].lower() == ".ps1" else ""
            if option in switches:
                index += 1
            elif option in valued_switches and index + 1 < len(tokens):
                index += 2
            elif not option.startswith("-"):
                # PowerShell also accepts an initial positional script path.
                return tokens[index] if ntpath.splitext(tokens[index])[1].lower() == ".ps1" else ""
            else:
                return ""
    elif console == "cmd.exe":
        # Multiple commands/redirections have mixed or ambiguous ownership.
        if any(character in arguments for character in "&|<>^()"):
            return ""
        while index < len(tokens) and tokens[index].lower() in {"/d", "/q", "/s"}:
            index += 1
        if index < len(tokens) and tokens[index].lower() in {"/c", "/k"}:
            path = tokens[index + 1] if index + 1 < len(tokens) else ""
            return path if ntpath.splitext(path)[1].lower() in {".exe", ".bat", ".cmd"} else ""
    return ""


def find_console_entries(entries: list[dict], atlas_root: str) -> list[dict]:
    """Return console shortcuts that invoke a script/executable in this root.

    Unknown/encoded commands and working-directory-only references are preserved:
    they require live review rather than guessing at ownership.
    """
    root = ntpath.normcase(ntpath.normpath(atlas_root))
    if not ntpath.isabs(root) or not ntpath.splitdrive(root)[0]:
        raise ValueError("Atlas root must be an absolute Windows path")
    found = []
    for entry in entries:
        target = str(entry.get("target", ""))
        leaf = ntpath.basename(target).lower()
        if leaf not in CONSOLE_NAMES and ntpath.splitext(leaf)[1] not in {".bat", ".cmd"}:
            continue
        invoked = _invoked_path(leaf, str(entry.get("arguments", "")))
        if _member(target, root) or _member(invoked, root):
            found.append(entry)
    return found


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    arguments = parser.parse_args()
    # PowerShell emits UTF-8, while windowless Windows Python defaults to cp1252.
    sys.stdin.reconfigure(encoding="utf-8")
    entries = json.load(sys.stdin)
    json.dump(find_console_entries(entries, arguments.root), sys.stdout)
