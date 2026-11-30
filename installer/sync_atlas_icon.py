"""Build multi-DPI Windows atlas.ico from the approved Atlas logo and update Atlas Dashboard.exe PE icon."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from io import BytesIO
from pathlib import Path
import shutil
import struct
from PIL import Image

ROOT = Path(r"D:\Atlas")
SOURCE_LOGO = ROOT / "app" / "companion" / "Atlas-logo.ico"
BACKUP_DIR = ROOT / "backups" / "icon-upgrade-20261122"
ICO_TARGETS = [
    ROOT / "atlas-dashboard" / "desktop-app" / "atlas.ico",
    ROOT / "atlas-dashboard" / "app" / "resources" / "app" / "atlas.ico",
    ROOT / "app" / "atlas.ico",
]
ELECTRON_EXE = ROOT / "atlas-dashboard" / "app" / "Atlas Dashboard.exe"
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
LANG_EN_US = 1033


def load_master_rgba(path: Path) -> Image.Image:
    raw = path.read_bytes()
    _, _, count = struct.unpack_from("<HHH", raw, 0)
    best_off, best_sz, best_dim = 0, 0, 0
    for idx in range(count):
        w, h, _, _, _, _, sz, off = struct.unpack_from("<BBBBHHII", raw, 6 + idx * 16)
        dim = (w or 256) * (h or 256)
        if dim >= best_dim:
            best_dim, best_off, best_sz = dim, off, sz
    return Image.open(BytesIO(raw[best_off : best_off + best_sz])).convert("RGBA")


def rgba_to_win32_dib(img: Image.Image) -> bytes:
    """Encode RGBA image as bottom-up 32-bit BGRA BITMAPINFOHEADER + XOR + AND mask."""
    w, h = img.size
    px = img.tobytes("raw", "BGRA")
    xor_rows = [px[y * w * 4 : (y + 1) * w * 4] for y in range(h - 1, -1, -1)]
    xor_bytes = b"".join(xor_rows)

    mask_stride = ((w + 31) // 32) * 4
    and_rows = bytearray(mask_stride * h)
    alpha = img.getchannel("A").tobytes()
    for y in range(h):
        src_y = h - 1 - y
        row_off = y * mask_stride
        for x in range(w):
            if alpha[src_y * w + x] == 0:
                and_rows[row_off + (x >> 3)] |= 0x80 >> (x & 7)

    bih = struct.pack(
        "<IiiHHIIiiII",
        40,
        w,
        h * 2,
        1,
        32,
        0,
        len(xor_bytes) + len(and_rows),
        0,
        0,
        0,
        0,
    )
    return bih + xor_bytes + bytes(and_rows)


def build_ico_bytes(master: Image.Image) -> tuple[bytes, list[tuple[int, bytes]]]:
    payloads: list[tuple[int, bytes]] = []
    for sz in SIZES:
        frame = master if master.size == (sz, sz) else master.resize((sz, sz), Image.Resampling.LANCZOS)
        if sz >= 256:
            buf = BytesIO()
            frame.save(buf, format="PNG", optimize=True)
            payloads.append((sz, buf.getvalue()))
        else:
            payloads.append((sz, rgba_to_win32_dib(frame)))

    header = bytearray(struct.pack("<HHH", 0, 1, len(payloads)))
    offset = 6 + 16 * len(payloads)
    blobs = bytearray()
    for sz, data in payloads:
        b_dim = 0 if sz >= 256 else sz
        header.extend(struct.pack("<BBBBHHII", b_dim, b_dim, 0, 0, 1, 32, len(data), offset))
        blobs.extend(data)
        offset += len(data)
    return bytes(header + blobs), payloads


def patch_pe_icon(exe_path: Path, payloads: list[tuple[int, bytes]]) -> None:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.BeginUpdateResourceW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL]
    k32.BeginUpdateResourceW.restype = wintypes.HANDLE
    k32.UpdateResourceW.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.WORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    k32.UpdateResourceW.restype = wintypes.BOOL
    k32.EndUpdateResourceW.argtypes = [wintypes.HANDLE, wintypes.BOOL]
    k32.EndUpdateResourceW.restype = wintypes.BOOL

    stage_path = exe_path.with_name("AtlasDashboard_iconstage.exe")
    shutil.copy2(exe_path, stage_path)
    try:
        h_upd = k32.BeginUpdateResourceW(str(stage_path), False)
        if not h_upd:
            raise OSError(f"BeginUpdateResourceW failed ({ctypes.get_last_error()})")

        grp = bytearray(struct.pack("<HHH", 0, 1, len(payloads)))
        for idx, (sz, data) in enumerate(payloads, start=1):
            b_dim = 0 if sz >= 256 else sz
            grp.extend(struct.pack("<BBBBHHIH", b_dim, b_dim, 0, 0, 1, 32, len(data), idx))
            buf = (ctypes.c_char * len(data)).from_buffer_copy(data)
            if not k32.UpdateResourceW(h_upd, 3, idx, LANG_EN_US, buf, len(data)):
                k32.EndUpdateResourceW(h_upd, True)
                raise OSError(f"UpdateResourceW RT_ICON({idx}) failed ({ctypes.get_last_error()})")

        grp_bytes = bytes(grp)
        grp_buf = (ctypes.c_char * len(grp_bytes)).from_buffer_copy(grp_bytes)
        if not k32.UpdateResourceW(h_upd, 14, 1, LANG_EN_US, grp_buf, len(grp_bytes)):
            k32.EndUpdateResourceW(h_upd, True)
            raise OSError(f"UpdateResourceW RT_GROUP_ICON(1) failed ({ctypes.get_last_error()})")

        if not k32.EndUpdateResourceW(h_upd, False):
            raise OSError(f"EndUpdateResourceW failed ({ctypes.get_last_error()})")

        shutil.move(str(stage_path), str(exe_path))
    finally:
        if stage_path.exists():
            stage_path.unlink(missing_ok=True)


def main() -> None:
    assert SOURCE_LOGO.exists(), f"Missing approved source logo: {SOURCE_LOGO}"
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    orig_ico = ICO_TARGETS[0]
    if orig_ico.exists() and not (BACKUP_DIR / "atlas.ico.before").exists():
        shutil.copy2(orig_ico, BACKUP_DIR / "atlas.ico.before")
    if ELECTRON_EXE.exists() and not (BACKUP_DIR / "Atlas Dashboard.exe.before").exists():
        shutil.copy2(ELECTRON_EXE, BACKUP_DIR / "Atlas Dashboard.exe.before")

    master = load_master_rgba(SOURCE_LOGO)
    assert master.size == (256, 256), f"Unexpected master size: {master.size}"
    ico_bytes, payloads = build_ico_bytes(master)

    for dst in ICO_TARGETS:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(ico_bytes)

    if ELECTRON_EXE.exists():
        patch_pe_icon(ELECTRON_EXE, payloads)

    # Self-check
    rsv, typ, cnt = struct.unpack_from("<HHH", ICO_TARGETS[0].read_bytes(), 0)
    assert (rsv, typ, cnt) == (0, 1, len(SIZES))
    print(f"Synced Atlas multi-DPI icon ({len(ico_bytes)} bytes, {cnt} frames: {SIZES}) + patched {ELECTRON_EXE.name}")


if __name__ == "__main__":
    main()
