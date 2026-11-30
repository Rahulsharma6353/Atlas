"""Literal, bounded file operations shared by packaging and recovery."""
import hashlib
import json
import os
from pathlib import Path
import stat


def safe_root(value):
    path = Path(os.path.abspath(value))
    for component in (path, *path.parents):
        if component.exists() or component.is_symlink():
            info = component.lstat()
            if component.is_symlink() or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f'Reparse point is not allowed: {component}')
    if not path.is_dir(): raise ValueError(f'Explicit existing folder required: {path}')
    return path


def bounded(root, relative):
    root = safe_root(root)
    relative = str(relative).replace('\\', '/')
    parts = relative.split('/')
    if not relative or any(p in ('', '.', '..') or ':' in p for p in parts) or relative.startswith('/'):
        raise ValueError(f'Unsafe relative path: {relative}')
    path = root.joinpath(*parts)
    for component in (path, *path.parents):
        if component == root: break
        if component.exists() or component.is_symlink():
            info = component.lstat()
            if component.is_symlink() or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f'Reparse point is not allowed: {component}')
    if not path.resolve().is_relative_to(root): raise ValueError('Path escaped selected folder')
    return path


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def write_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name+'.tmp')
    temporary.write_text(json.dumps(value, indent=2), encoding='utf-8')
    temporary.replace(path)
