"""Atlas native file tool: list, organize, find, rename/move and undo, all on disk.

Pure stdlib. Nothing here opens a window or launches Explorer; every change is a
same-volume rename recorded in an undo manifest. Atlas never deletes files.
"""
import json
import os
import re
import stat
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ATLAS_DIR = ROOT.parent
MANIFEST_DIR = ROOT / "data" / "file-ops"
LOCK = threading.Lock()
RECENT_SECONDS = 120

CATEGORIES = {
    "Images": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg", ".tif", ".tiff", ".heic", ".heif",
               ".ico", ".raw", ".cr2", ".nef", ".arw", ".dng", ".psd", ".avif", ".jfif"},
    "Videos": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".mpg", ".mpeg", ".3gp", ".vob"},
    "Audio": {".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a", ".wma", ".opus", ".aiff", ".aif", ".mid", ".midi", ".amr"},
    "PDFs": {".pdf"},
    "Documents": {".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".tex", ".epub", ".mobi", ".pages", ".wpd", ".xps", ".oxps"},
    "Spreadsheets": {".xls", ".xlsx", ".xlsm", ".xlsb", ".ods", ".csv", ".tsv", ".numbers"},
    "Presentations": {".ppt", ".pptx", ".pptm", ".odp", ".key", ".pps", ".ppsx"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".iso", ".cab", ".zst", ".img"},
    "Installers": {".exe", ".msi", ".msix", ".msixbundle", ".appx", ".appxbundle", ".apk", ".xapk", ".dmg", ".pkg", ".deb", ".rpm"},
    "Code": {".py", ".js", ".mjs", ".jsx", ".tsx", ".html", ".htm", ".css", ".json", ".xml", ".java", ".c", ".h",
             ".cpp", ".hpp", ".cs", ".go", ".rs", ".php", ".rb", ".kt", ".swift", ".sh", ".ps1", ".bat", ".cmd",
             ".ipynb", ".sql", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".lua", ".dart", ".vue"},
    "Fonts": {".ttf", ".otf", ".woff", ".woff2", ".fon"},
    "Torrents": {".torrent"},
}
CATEGORY_ORDER = list(CATEGORIES) + ["Other"]
EXT_TO_CATEGORY = {ext: name for name, exts in CATEGORIES.items() for ext in exts}
PARTIAL_EXTS = {".crdownload", ".part", ".partial", ".tmp", ".opdownload", ".download", ".!ut", ".aria2"}
SKIP_NAMES = {"desktop.ini", "thumbs.db", ".ds_store", "icon\r"}
SHORTCUT_EXTS = {".lnk", ".url"}

KNOWN_FOLDERS = {
    "downloads": ("Downloads", "{374DE290-123F-4565-9164-39C4925E467B}"),
    "desktop": ("Desktop", "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}"),
    "documents": ("Documents", "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"),
    "pictures": ("Pictures", "{33E28130-4E1E-4676-835A-98395C3BC3BB}"),
    "videos": ("Videos", "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}"),
    "music": ("Music", "{4BD8D571-6D19-48D3-BE97-422220080E43}"),
}
ALIASES = {"download": "downloads", "downloads": "downloads", "desktop": "desktop", "document": "documents",
           "documents": "documents", "docs": "documents", "my documents": "documents", "picture": "pictures",
           "pictures": "pictures", "photos": "pictures", "video": "videos", "videos": "videos", "music": "music"}


class FileToolError(ValueError):
    """User-facing refusal or failure; the message is safe to show and speak."""


def _known_folder(guid):
    if os.name != "nt":
        return None
    try:
        import ctypes
        import uuid
        buf = ctypes.create_string_buffer(uuid.UUID(guid).bytes_le, 16)
        ptr = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(buf, 0, None, ctypes.byref(ptr)) != 0:
            return None
        try:
            return Path(ptr.value)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(ptr)
    except Exception:
        return None


def _protected_roots():
    roots = [ATLAS_DIR]
    for var in ("SystemRoot", "WINDIR", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData",
                "APPDATA", "LOCALAPPDATA"):
        value = os.environ.get(var)
        if value:
            roots.append(Path(value))
    if os.name == "nt":
        roots += [Path(r"C:\Windows"), Path(r"C:\Program Files"), Path(r"C:\Program Files (x86)"), Path(r"C:\ProgramData")]
    else:
        roots += [Path(p) for p in ("/bin", "/boot", "/dev", "/etc", "/lib", "/proc", "/sbin", "/sys", "/usr", "/var")]
    return roots


def _norm(path):
    return os.path.normcase(os.path.abspath(str(path))).rstrip("\\/")


def check_allowed(path):
    path = Path(os.path.abspath(str(path)))
    norm = _norm(path)
    if path.parent == path or len(path.parts) <= 1:
        raise FileToolError(f"I won't reorganize a whole drive ({path}). Name a specific folder.")
    if norm == _norm(Path.home()):
        raise FileToolError("I won't reorganize your whole user folder. Name a folder inside it, like Downloads.")
    for root in _protected_roots():
        r = _norm(root)
        if norm == r or norm.startswith(r + os.sep):
            raise FileToolError(f"{path} is a protected system or Atlas folder, so I won't change it.")
    return path


def resolve_folder(name):
    """Map a spoken folder name or absolute path to an allowed existing directory."""
    raw = str(name or "").strip().strip("\"'").rstrip(".!?")
    key = re.sub(r"^(?:my|the)\s+", "", raw.lower())
    key = re.sub(r"\s+folder$", "", key).strip()
    key = ALIASES.get(key, key)
    if key in KNOWN_FOLDERS:
        label, guid = KNOWN_FOLDERS[key]
        path = _known_folder(guid) or (Path.home() / label)
    else:
        path = Path(os.path.expandvars(os.path.expanduser(raw)))
        if not path.is_absolute():
            raise FileToolError(f"I don't know a folder called '{raw}'. Say Downloads, Desktop, Documents, "
                                "Pictures, Videos, Music, or give a full path.")
        if not path.exists() and raw.lower().endswith(" folder"):
            path = Path(raw[:-7].rstrip())
    if not path.is_dir():
        raise FileToolError(f"I can't find the folder {path}.")
    return check_allowed(path)


def display_name(path):
    path = Path(path)
    for key, (label, guid) in KNOWN_FOLDERS.items():
        known = _known_folder(guid) or (Path.home() / label)
        if _norm(known) == _norm(path):
            return label
    return str(path)


def category_for(name):
    return EXT_TO_CATEGORY.get(Path(name).suffix.lower(), "Other")


def _is_hidden_or_system(entry):
    if entry.name.startswith((".", "~$")):
        return True
    attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    return bool(attrs & (getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 2) | getattr(stat, "FILE_ATTRIBUTE_SYSTEM", 4)))


def skip_reason(entry, now=None):
    """Why a top-level entry must not be moved, or None if it is safe to organize."""
    now = time.time() if now is None else now
    if entry.is_symlink():
        return "link"
    if not entry.is_file(follow_symlinks=False):
        return "folder"
    lower = entry.name.lower()
    suffix = Path(lower).suffix
    if lower in SKIP_NAMES:
        return "system"
    if suffix in PARTIAL_EXTS:
        return "downloading"
    if suffix in SHORTCUT_EXTS:
        return "shortcut"
    try:
        if _is_hidden_or_system(entry):
            return "hidden"
        if now - entry.stat().st_mtime < RECENT_SECONDS:
            return "recent"
    except OSError:
        return "unreadable"
    return None


def human_size(size):
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024


def list_folder(path, top=5):
    path = Path(path)
    counts, sizes, files, folders, hidden = {}, {}, [], 0, 0
    with os.scandir(path) as it:
        for entry in it:
            try:
                if entry.is_dir(follow_symlinks=False):
                    folders += 1
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                if _is_hidden_or_system(entry) or entry.name.lower() in SKIP_NAMES:
                    hidden += 1
                    continue
                size = entry.stat().st_size
            except OSError:
                continue
            cat = category_for(entry.name)
            counts[cat] = counts.get(cat, 0) + 1
            sizes[cat] = sizes.get(cat, 0) + size
            files.append((size, entry.name))
    files.sort(reverse=True)
    return {"path": str(path), "files": len(files), "folders": folders, "hidden": hidden,
            "total_size": sum(sizes.values()),
            "counts": {c: counts[c] for c in CATEGORY_ORDER if c in counts},
            "sizes": {c: sizes[c] for c in CATEGORY_ORDER if c in sizes},
            "largest": [{"name": n, "size": s} for s, n in files[:top]]}


def unique_target(folder, name):
    target = Path(folder) / name
    if not target.exists():
        return target
    stem, suffix = Path(name).stem, Path(name).suffix
    n = 2
    while (Path(folder) / f"{stem} ({n}){suffix}").exists():
        n += 1
    return Path(folder) / f"{stem} ({n}){suffix}"


def _write_manifest(manifest, manifest_dir):
    manifest_dir = Path(manifest_dir)
    manifest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    out = manifest_dir / f"{stamp}.json"
    manifest["manifest"] = str(out)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, out)
    return out


def _move(src, dst):
    # Same-volume rename only: never copies-then-deletes and fails rather than overwrite.
    if Path(dst).exists():
        raise FileExistsError(str(dst))
    os.rename(src, dst)


def organize_folder(path, mode="type", manifest_dir=None, now=None):
    if mode != "type":
        raise FileToolError("Only organizing by file type is supported right now.")
    path = check_allowed(path)
    manifest_dir = MANIFEST_DIR if manifest_dir is None else Path(manifest_dir)
    now = time.time() if now is None else now
    moves, skipped, failed, created = [], {}, [], []
    with LOCK:
        with os.scandir(path) as it:
            entries = sorted(it, key=lambda e: e.name.lower())
        for entry in entries:
            reason = skip_reason(entry, now)
            if reason:
                if reason != "folder":
                    skipped[reason] = skipped.get(reason, 0) + 1
                continue
            cat = category_for(entry.name)
            dest_dir = path / cat
            try:
                if not dest_dir.exists():
                    dest_dir.mkdir()
                    created.append(str(dest_dir))
                elif not dest_dir.is_dir():
                    raise FileToolError(f"{dest_dir.name} exists but is not a folder")
                target = unique_target(dest_dir, entry.name)
                _move(entry.path, target)
                moves.append({"src": entry.path, "dst": str(target), "category": cat})
            except (OSError, FileToolError) as exc:
                failed.append({"name": entry.name, "error": str(exc)})
        counts = {}
        for m in moves:
            counts[m["category"]] = counts.get(m["category"], 0) + 1
        result = {"op": "organize", "folder": str(path), "mode": mode, "at": datetime.now().isoformat(timespec="seconds"),
                  "moved": len(moves), "counts": {c: counts[c] for c in CATEGORY_ORDER if c in counts},
                  "skipped": skipped, "failed": failed, "created_dirs": created, "moves": moves, "undone": False}
        if moves or created:
            _write_manifest(result, manifest_dir)
        else:
            result["manifest"] = None
    return result


def _manifests(manifest_dir):
    d = Path(manifest_dir)
    return sorted(d.glob("*.json"), reverse=True) if d.is_dir() else []


def undo_last(path=None, manifest_dir=None):
    """Reverse the most recent not-yet-undone operation (optionally for one folder)."""
    manifest_dir = MANIFEST_DIR if manifest_dir is None else Path(manifest_dir)
    with LOCK:
        for file in _manifests(manifest_dir):
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if data.get("undone"):
                continue
            if path is not None and _norm(data.get("folder", "")) != _norm(path):
                continue
            restored, missing, failed = 0, 0, []
            for move in reversed(data.get("moves", [])):
                src, dst = Path(move["src"]), Path(move["dst"])
                if not dst.exists():
                    missing += 1
                    continue
                try:
                    target = src if not src.exists() else unique_target(src.parent, src.name)
                    _move(dst, target)
                    restored += 1
                except OSError as exc:
                    failed.append({"name": dst.name, "error": str(exc)})
            removed = []
            for folder in reversed(data.get("created_dirs", [])):
                try:
                    os.rmdir(folder)  # only succeeds when empty
                    removed.append(folder)
                except OSError:
                    pass
            data.update(undone=True, undone_at=datetime.now().isoformat(timespec="seconds"),
                        undo_result={"restored": restored, "missing": missing, "failed": failed, "removed_dirs": removed})
            tmp = file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, file)
            return {"op": data.get("op"), "folder": data.get("folder"), "restored": restored, "missing": missing,
                    "failed": failed, "removed_dirs": removed, "manifest": str(file)}
    return None


def find_files(path, query, limit=20, max_entries=20000):
    path = Path(path)
    q = query.strip().lower().strip("\"'")
    ext = None
    m = re.fullmatch(r"\.?([a-z0-9]{1,6})s?", q)
    if m and ("." + m.group(1) in EXT_TO_CATEGORY or q.startswith(".")):
        ext = "." + m.group(1)
    cat = next((c for c in CATEGORY_ORDER if c.lower() in (q, q + "s", q.rstrip("s") + "s")), None)
    results, seen = [], 0
    for dirpath, dirnames, filenames in os.walk(path):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            seen += 1
            low = name.lower()
            if (ext and low.endswith(ext)) or (cat and category_for(name) == cat) or (not ext and not cat and q in low):
                results.append(str(Path(dirpath) / name))
            if seen > max_entries or len(results) >= limit:
                return results
    return results


def _locate(folder, name):
    folder = Path(folder)
    direct = folder / name
    if direct.is_file():
        return direct
    hits = [p for p in folder.iterdir() if p.is_file() and p.name.lower() == name.lower()]
    if not hits:
        hits = [p for p in folder.iterdir() if p.is_file() and p.stem.lower() == name.lower()]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        raise FileToolError(f"More than one file in {display_name(folder)} matches '{name}'. Use the full file name.")
    raise FileToolError(f"I can't find a file named '{name}' in {display_name(folder)}.")


def _single_move(op, src, dst, manifest_dir):
    check_allowed(src.parent)
    check_allowed(dst.parent)
    with LOCK:
        target = unique_target(dst.parent, dst.name)
        _move(src, target)
        record = {"op": op, "folder": str(src.parent), "at": datetime.now().isoformat(timespec="seconds"),
                  "moved": 1, "moves": [{"src": str(src), "dst": str(target), "category": category_for(target.name)}],
                  "created_dirs": [], "undone": False}
        _write_manifest(record, MANIFEST_DIR if manifest_dir is None else manifest_dir)
    return record


def rename_file(folder, name, new_name, manifest_dir=None):
    if not new_name or re.search(r'[\\/:*?"<>|]', new_name) or new_name in (".", ".."):
        raise FileToolError("That new name isn't a valid Windows file name.")
    src = _locate(folder, name)
    if not Path(new_name).suffix and src.suffix:
        new_name += src.suffix
    return _single_move("rename", src, src.parent / new_name, manifest_dir)


def move_file(folder, name, dest_folder, manifest_dir=None):
    src = _locate(folder, name)
    dest = Path(dest_folder)
    if os.path.splitdrive(str(src))[0].lower() != os.path.splitdrive(str(dest))[0].lower():
        raise FileToolError("Moving between drives isn't supported yet; pick a folder on the same drive.")
    return _single_move("move", src, dest / src.name, manifest_dir)


def _extract_pdf_text(path: Path) -> str:
    try:
        import pypdf  # type: ignore
        reader = pypdf.PdfReader(str(path))
        return "\n".join(page.extract_text() or "" for page in reader.pages[:25]).strip()
    except Exception:
        pass
    try:
        import fitz  # type: ignore
        with fitz.open(str(path)) as doc:
            return "\n".join(page.get_text() for page in list(doc)[:25]).strip()
    except Exception:
        pass
    import zlib
    raw = path.read_bytes()
    chunks = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, re.S):
        stream = m.group(1)
        for data in (stream,):
            try:
                data = zlib.decompress(stream)
            except Exception:
                pass
            for lit in re.findall(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)", data):
                try:
                    chunks.append(lit.decode("latin-1", errors="ignore"))
                except Exception:
                    pass
    if chunks:
        return " ".join(chunks).strip()
    # Fallback for plain-text files with .pdf extension in tests
    try:
        txt = raw.decode("utf-8", errors="ignore").strip()
        if txt and not txt.startswith("%PDF"):
            return txt
    except Exception:
        pass
    return ""


def _extract_docx_text(path: Path) -> str:
    import zipfile
    import xml.etree.ElementTree as ET
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as zf:
                xml_bytes = zf.read("word/document.xml")
            root = ET.fromstring(xml_bytes)
            return " ".join(t.strip() for t in root.itertext() if t and t.strip())
    except Exception:
        pass
    return path.read_text(encoding="utf-8", errors="replace").strip()


def read_file_text(file_path, max_chars=8000) -> str:
    """Extract readable text from PDF, DOCX, CSV, JSON, Markdown, code, or plain-text files."""
    path = Path(file_path)
    check_allowed(path.parent)
    if not path.is_file():
        raise FileToolError(f"I can't find '{path.name}'.")
    ext = path.suffix.lower()
    if ext == ".pdf":
        text = _extract_pdf_text(path)
    elif ext == ".docx":
        text = _extract_docx_text(path)
    elif ext in CATEGORIES["Images"] | CATEGORIES["Videos"] | CATEGORIES["Audio"] | CATEGORIES["Archives"] | CATEGORIES["Installers"] | CATEGORIES["Fonts"]:
        raise FileToolError(f"'{path.name}' is a binary {category_for(path.name).lower().rstrip('s')} file and cannot be read as text.")
    else:
        text = path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"\r\n?", "\n", text).strip()
    return text[:max_chars]


def summarize_file(folder, name=None, kind=None, max_chars=8000):
    """Locate a named or newest file in folder, extract its text, and build a concise summary."""
    folder = check_allowed(folder)
    target = None
    if name:
        try:
            target = _locate(folder, name)
        except FileToolError:
            # Also check one level down inside organized category folders
            for cat_dir in folder.iterdir():
                if cat_dir.is_dir() and cat_dir.name in CATEGORIES:
                    try:
                        target = _locate(cat_dir, name)
                        break
                    except FileToolError:
                        continue
            if target is None:
                raise
    else:
        q = (kind or "").strip().lower().lstrip(".")
        ext = ("." + q) if q and ("." + q in EXT_TO_CATEGORY) else None
        cat = next((c for c in CATEGORY_ORDER if q and c.lower() in (q, q + "s", q.rstrip("s") + "s")), None)
        candidates = []
        search_dirs = [folder] + [d for d in folder.iterdir() if d.is_dir() and d.name in CATEGORIES]
        for d in search_dirs:
            for p in d.iterdir():
                if not p.is_file() or p.name.startswith(".") or p.name.lower() in SKIP_NAMES:
                    continue
                if p.suffix.lower() in (PARTIAL_EXTS | SHORTCUT_EXTS):
                    continue
                if ext and p.suffix.lower() != ext:
                    continue
                if cat and category_for(p.name) != cat:
                    continue
                try:
                    candidates.append((p.stat().st_mtime, p))
                except OSError:
                    continue
        if not candidates:
            label = f" {kind}" if kind else ""
            raise FileToolError(f"I couldn't find any{label} files to read in {display_name(folder)}.")
        candidates.sort(key=lambda item: item[0], reverse=True)
        target = candidates[0][1]

    text = read_file_text(target, max_chars=max_chars)
    words = text.split()
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    preview = "\n".join(lines[:6])[:600] if lines else "(No extractable text found)"
    return {
        "path": str(target),
        "name": target.name,
        "size": target.stat().st_size,
        "words": len(words),
        "lines": len(lines),
        "text": text,
        "summary": preview,
    }


# ---------------------------------------------------------------- natural language
VERBS = r"(?:arrange|re-?arrange|organi[sz]e|re-?organi[sz]e|sort(?:\s+out)?|clean\s*up|clean|tidy(?:\s+up)?|declutter|categori[sz]e|group)"
FOLDER_WORDS = r"(?:downloads?|desktop|documents?|docs|pictures?|photos|videos?|music)"
PATH_RE = r"([A-Za-z]:[\\/][^\"<>|?*\r\n]*)"
if os.name != "nt":  # lets the tests run on POSIX too
    PATH_RE = r"([A-Za-z]:[\\/][^\"<>|?*\r\n]*|/[^\"<>|?*\r\n]+)"
QUESTION_RE = re.compile(r"^(?:how\s+(?:do|can|should|would)\s+(?:i|we|you)|how\s+to|what(?:'s| is)\s+the\s+best\s+way|should\s+i|why)\b", re.I)


def _folder_in(text):
    m = re.search(r"[\"']" + PATH_RE + r"[\"']", text) or re.search(PATH_RE, text)
    if m:
        return m.group(1).strip().rstrip(".!?,")
    m = re.search(r"\b" + FOLDER_WORDS + r"\b", text, re.I)
    return m.group(0) if m else None


def parse_intent(text):
    """Return (op, args) for a file-management request, or None. Deterministic, no model."""
    t = " ".join(str(text or "").strip().split())
    t = re.sub(r"^(?:hey\s+)?atlas[\s,:-]*", "", t, flags=re.I)
    t = re.sub(r"^(?:please|can you|could you|would you|will you|kindly)\s+", "", t, flags=re.I)
    t = re.sub(r"^(?:please)\s+", "", t, flags=re.I).strip().rstrip(".!?")
    if not t or len(t) > 400 or QUESTION_RE.search(t):
        return None
    low = t.lower()
    if re.match(r"(?:remember|remind|note|save|schedule|teach|draft|don'?t|do not|never|stop|tell me how|explain)\b", low) \
            or re.search(r"\b(?:tomorrow|later|tonight|every\s+(?:day|week|morning|night)|daily|weekly)\b", low):
        return None
    if re.search(r"\bundo\b", low) and re.search(r"\b(?:organi[sz]|arrang|sort|clean|tidy|file|move|rename|that)", low):
        if re.search(r"\b(?:task|demonstration|typing|text|edit)\b", low):
            return None
        return ("undo", {"folder": _folder_in(t)})
    if re.fullmatch(r"put (?:the |my )?(?:files|downloads|them) back(?: (?:where they were|in place))?", low):
        return ("undo", {"folder": None})
    if re.search(r"^(?:delete|remove|erase|trash|wipe)\b", low) and (_folder_in(t) or re.search(r"\bfiles?\b", low)):
        return ("delete", {})
    m = re.fullmatch(r"rename\s+(?:the\s+)?(?:file\s+)?[\"']?(.+?)[\"']?\s+(?:in|from)\s+(?:my\s+|the\s+)?(\S+(?:\s+folder)?)\s+to\s+[\"']?(.+?)[\"']?", t, re.I)
    if m and _folder_in(m.group(2)):
        return ("rename", {"name": m.group(1), "folder": m.group(2), "new_name": m.group(3)})
    m = re.fullmatch(r"rename\s+(?:the\s+)?(?:file\s+)?[\"']?(.+?)[\"']?\s+to\s+[\"']?(.+?)[\"']?\s+in\s+(?:my\s+|the\s+)?(.+)", t, re.I)
    if m and _folder_in(m.group(3)):
        return ("rename", {"name": m.group(1), "new_name": m.group(2), "folder": m.group(3)})
    m = re.fullmatch(r"move\s+(?:the\s+)?(?:file\s+)?[\"']?(.+?)[\"']?\s+from\s+(?:my\s+|the\s+)?(.+?)\s+(?:to|into)\s+(?:my\s+|the\s+)?(.+)", t, re.I)
    if m and _folder_in(m.group(2)) and _folder_in(m.group(3)):
        return ("move", {"name": m.group(1), "folder": m.group(2), "dest": m.group(3)})
    m = re.fullmatch(r"(?:find|search(?:\s+for)?|look\s+for|locate)\s+(?:all\s+|my\s+|the\s+)?(.+?)\s+(?:files?\s+)?in\s+(?:my\s+|the\s+)?(.+)", t, re.I)
    if m and _folder_in(m.group(2)):
        return ("find", {"query": re.sub(r"\s+files?$", "", m.group(1), flags=re.I), "folder": _folder_in(m.group(2))})
    m = re.fullmatch(r"(?:read|summari[sz]e|extract\s+text\s+from)\s+(?:the\s+)?(?:latest|newest|most\s+recent)(?:\s+([a-z0-9.]+?))?(?:\s+file|\s+document)?\s+(?:in|on|from)\s+(?:my\s+|the\s+)?(.+)", t, re.I)
    if m and _folder_in(m.group(2)):
        kind = (m.group(1) or "").strip()
        if kind.lower() in ("file", "document"):
            kind = ""
        return ("read", {"folder": _folder_in(m.group(2)), "latest": True, "kind": kind})
    m = re.fullmatch(r"(?:read|summari[sz]e|extract\s+text\s+from)\s+(?:the\s+)?(?:file\s+|document\s+|pdf\s+)?[\"']?([^\"']+?)[\"']?\s+(?:in|on|from)\s+(?:my\s+|the\s+)?(.+)", t, re.I)
    if m and _folder_in(m.group(2)):
        target_name = m.group(1).strip()
        if target_name.lower() not in ("files", "all files", "the files", "my files", "everything", "contents", "all", "what's", "what is") and not _folder_in(target_name):
            return ("read", {"folder": _folder_in(m.group(2)), "name": target_name})
    folder = _folder_in(t)
    if folder and re.search(r"\b" + VERBS + r"\b", low) and not re.search(r"\bsort(?:ed)?\s+(?:it\s+|them\s+)?by\b", low):
        return ("organize", {"folder": folder})
    if folder and re.search(r"^(?:what(?:'s|s| is| are)?\s+(?:all\s+)?(?:in|inside)|what\s+files\s+(?:are|do i have)\s+in|list\b|show\s+(?:me\s+)?(?:the\s+|my\s+)?(?:files|contents|what)|how\s+many\s+files|summari[sz]e|check\s+(?:my\s+)?" + FOLDER_WORDS + r")", low):
        return ("list", {"folder": folder})
    return None


def _counts_text(counts):
    return ", ".join(f"{n} {c}" for c, n in counts.items())


def handle_request(text, *, source="chat", manifest_dir=None):
    """Run a recognised file request. Returns a plain-English answer dict, or None if not a file request."""
    intent = parse_intent(text)
    if not intent:
        return None
    op, args = intent
    voice = source == "voice"
    try:
        if op == "delete":
            return {"answer": "I don't delete files. Deleting is turned off for safety. I can organize, move, rename or find files instead.",
                    "op": op}
        if op == "undo":
            folder = resolve_folder(args["folder"]) if args.get("folder") else None
            res = undo_last(folder, manifest_dir)
            if not res:
                return {"answer": "There's no file change to undo.", "op": op}
            where = display_name(res["folder"])
            answer = f"Undone. I put {res['restored']} file{'s' if res['restored'] != 1 else ''} back where they were in {where}."
            if res["missing"]:
                answer += f" {res['missing']} had already been moved or removed, so I left them."
            if res["failed"]:
                answer += f" {len(res['failed'])} couldn't be moved back because they're in use."
            return {"answer": answer, "op": op, "result": res}
        folder = resolve_folder(args["folder"])
        where = display_name(folder)
        if op == "organize":
            res = organize_folder(folder, manifest_dir=manifest_dir)
            if not res["moved"]:
                answer = f"{where} is already tidy. There were no loose files to sort."
            else:
                answer = (f"Organized {res['moved']} file{'s' if res['moved'] != 1 else ''} in {where}: "
                          f"{_counts_text(res['counts'])}.")
            skipped = sum(res["skipped"].values())
            if skipped:
                answer += (f" I left {skipped} alone (still downloading, just changed, hidden or shortcuts).")
            if res["failed"]:
                answer += f" {len(res['failed'])} couldn't be moved because they're open in another app."
            if res["moved"]:
                answer += " Say 'undo organize' to put them back."
            return {"answer": answer, "op": op, "result": {k: v for k, v in res.items() if k != "moves"}}
        if op == "list":
            res = list_folder(folder)
            if not res["files"]:
                answer = f"{where} has no loose files" + (f", just {res['folders']} folder{'s' if res['folders'] != 1 else ''}." if res["folders"] else ".")
            else:
                answer = (f"{where} has {res['files']} file{'s' if res['files'] != 1 else ''} ({human_size(res['total_size'])}) "
                          f"and {res['folders']} folder{'s' if res['folders'] != 1 else ''}: {_counts_text(res['counts'])}.")
                if res["largest"] and not voice:
                    answer += " Largest: " + ", ".join(f"{f['name']} ({human_size(f['size'])})" for f in res["largest"][:3]) + "."
                if res["files"] >= 10:
                    answer += f" Say 'organize my {where.lower() if where in [v[0] for v in KNOWN_FOLDERS.values()] else 'folder'}' to sort them into folders."
            return {"answer": answer, "op": op, "result": res}
        if op == "find":
            hits = find_files(folder, args["query"])
            if not hits:
                return {"answer": f"I found no files matching '{args['query']}' in {where}.", "op": op, "result": []}
            shown = hits[:5 if voice else 15]
            names = [os.path.relpath(h, folder) for h in shown]
            answer = f"Found {len(hits)}{'+' if len(hits) >= 20 else ''} in {where}: " + ", ".join(names) + "."
            return {"answer": answer, "op": op, "result": hits}
        if op == "rename":
            rec = rename_file(folder, args["name"].strip(), args["new_name"].strip(), manifest_dir)
            m = rec["moves"][0]
            return {"answer": f"Renamed {Path(m['src']).name} to {Path(m['dst']).name} in {where}. Say 'undo file change' to revert.",
                    "op": op, "result": rec}
        if op == "move":
            dest = resolve_folder(_folder_in(args["dest"]) or args["dest"])
            rec = move_file(folder, args["name"].strip(), dest, manifest_dir)
            m = rec["moves"][0]
            return {"answer": f"Moved {Path(m['src']).name} from {where} to {display_name(dest)}. Say 'undo file change' to revert.",
                    "op": op, "result": rec}
        if op == "read":
            res = summarize_file(folder, name=args.get("name"), kind=args.get("kind"))
            answer = f"{res['name']} ({human_size(res['size'])}, {res['words']} words) in {where}:\n{res['summary']}"
            return {"answer": answer, "op": op, "result": res}
    except FileToolError as exc:
        return {"answer": str(exc), "op": op, "error": True}
    except OSError as exc:
        return {"answer": f"I couldn't finish that file task: {exc.strerror or exc}.", "op": op, "error": True}
    return None


CAPABILITY_NOTE = ("Atlas Core has a built-in background file tool (no window opens): it can list what's in a folder, "
                   "organize/arrange/sort a folder's loose files into category subfolders (Images, Videos, Documents, PDFs, "
                   "Installers, Archives, etc.), find files, rename or move a file, and undo the last change. It never deletes. "
                   "Supported folders: Downloads, Desktop, Documents, Pictures, Videos, Music, or a full path. If such a request "
                   "reaches you, do not say Atlas can't do it; tell the user to phrase it like 'organize my downloads', "
                   "'what's in my downloads', or 'undo organize'.")
