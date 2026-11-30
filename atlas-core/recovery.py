"""Small, local recovery checkpoints for Atlas's executable code."""
import json
import py_compile
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path


TRACKED = ("atlas-core/*.py", "atlas-dashboard/index.html")


def _tracked(root):
    root = Path(root)
    return [path for pattern in TRACKED for path in root.glob(pattern) if path.is_file()]


def checkpoint(root):
    root = Path(root)
    backup = root / "atlas-core" / "data" / "recovery" / uuid.uuid4().hex[:12]
    files = []
    for source in _tracked(root):
        relative = source.relative_to(root)
        destination = backup / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        files.append(str(relative).replace("\\", "/"))
    manifest = {"state": "pending", "created_at": time.time(), "files": files}
    (backup / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    pointer = root / "atlas-core" / "data" / "recovery" / "latest.json"
    pointer.write_text(json.dumps({"backup": str(backup)}), encoding="utf-8")
    return backup


def validate(root):
    root = Path(root)
    for source in root.glob("atlas-core/*.py"):
        py_compile.compile(str(source), doraise=True)
    index = root / "atlas-dashboard" / "index.html"
    html = index.read_text(encoding="utf-8") if index.exists() else ""
    if "</html>" not in html:
        raise RuntimeError("Dashboard HTML is incomplete")
    node = shutil.which("node")
    if node:
        for script in re.findall(r"<script>(.*?)</script>", html, re.S):
            result = subprocess.run([node, "--check", "-"], input=script, text=True,
                                    encoding="utf-8", capture_output=True, timeout=10)
            if result.returncode:
                raise RuntimeError("Dashboard script has a syntax error: " + result.stderr[-500:])


def mark_validated(backup):
    manifest_path = Path(backup) / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["state"] = "validated"
    manifest["validated_at"] = time.time()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")


def restore(root, backup):
    root = Path(root)
    backup = Path(backup)
    manifest_path = backup / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if backup.parent.resolve() != (root / "atlas-core" / "data" / "recovery").resolve():
        raise ValueError("Backup is outside Atlas recovery")
    for relative in manifest["files"]:
        source = (backup / relative).resolve()
        destination = (root / relative).resolve()
        if not source.is_file() or not source.is_relative_to(backup.resolve()) or not destination.is_relative_to(root.resolve()):
            raise ValueError("Invalid recovery file")
        shutil.copy2(source, destination)
    manifest["state"] = "restored"
    manifest["restored_at"] = time.time()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return len(manifest["files"])


def recent_validated_backup(root, max_age=300):
    root = Path(root)
    pointer = root / "atlas-core" / "data" / "recovery" / "latest.json"
    try:
        backup = Path(json.loads(pointer.read_text(encoding="utf-8"))["backup"])
        manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
        if manifest["state"] == "validated" and time.time() - manifest["validated_at"] < max_age:
            return backup
    except (OSError, ValueError, KeyError):
        pass
    return None
