"""Unpacking archives safely, and taking the dangerous parts out of reporters' files.

Settings may name post-processing programs (post_process), which OrcaSlicer runs on G-code export: a
reporter's project, preset or G-code could run anything on this machine. sanitize_* write a copy with
post_process emptied, keeping the original as uploaded; file_has_script finds one (the guard uses it).
"""

import io
import json
import os
import re
import shutil
import stat
import zipfile

MAX_ENTRIES = 5000
MAX_TOTAL = 2 << 30          # 2 GB unpacked
MAX_RATIO = 200              # unpacked / packed, against zip bombs
TEXT_POST_PROCESS = re.compile(rb"^([ \t]*;?[ \t]*post_process[ \t]*=)[ \t]*\S[^\r\n]*", re.M)  # a non-empty value
CONFIG_SUFFIXES = (".config", ".json", ".ini")           # settings files, inside an archive or alone
TEXT_SUFFIXES = CONFIG_SUFFIXES + (".gcode",)             # a G-code's settings block carries post_process too
ZIP_SUFFIXES = (".3mf", ".orca_printer", ".orca_filament")  # zips of settings OrcaSlicer loads
SCAN_WHOLE = 64 << 20                                     # bigger text files: the head and the tail are read


class UnsafeArchive(ValueError):
    pass


def _check_zip(zf, packed_size):
    infos = zf.infolist()
    if len(infos) > MAX_ENTRIES:
        raise UnsafeArchive(f"{len(infos)} entries")
    total = sum(i.file_size for i in infos)
    if total > MAX_TOTAL or (packed_size and total > MAX_RATIO * max(packed_size, 1 << 20)):
        raise UnsafeArchive(f"{total} bytes unpacked")
    return infos


def safe_extract(src, dest):
    """Unpack a zip into dest. Refuses absolute paths, '..', symlinks, too many entries and zip bombs."""
    with zipfile.ZipFile(src) as zf:
        infos = _check_zip(zf, os.path.getsize(src))
        root = os.path.realpath(dest)
        os.makedirs(root, exist_ok=True)
        for info in infos:
            name = info.filename
            if name.startswith("/") or "\\" in name or any(p == ".." for p in name.split("/")):
                raise UnsafeArchive(f"bad path {name!r}")
            if stat.S_ISLNK(info.external_attr >> 16):
                continue  # never create symlinks from an archive
            target = os.path.realpath(os.path.join(root, name))
            if not target.startswith(root + os.sep) and target != root:
                raise UnsafeArchive(f"bad path {name!r}")
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(info) as r, open(target, "wb") as w:
                shutil.copyfileobj(r, w, 1 << 20)


def names_script(value):
    """Whether a post_process value names a program, as OrcaSlicer judges it (McpReplaySummary.cpp):
    a text that isn't empty, a list holding one, or a {"value": ...} entry whose value names one."""
    if isinstance(value, str):
        return value != ""
    if isinstance(value, dict):
        return "value" in value and names_script(value["value"])
    return isinstance(value, list) and any(names_script(v) for v in value)


def _json_scripts(obj, clean=False):
    """Whether a parsed JSON value sets post_process anywhere in it; with clean, empty each one."""
    found = False
    if isinstance(obj, dict):
        for key in list(obj):
            if key == "post_process" and names_script(obj[key]):
                found = True
                if clean:
                    obj[key] = [] if isinstance(obj[key], list) else ""
            elif _json_scripts(obj[key], clean):
                found = True
    elif isinstance(obj, list):
        for item in obj:
            found |= _json_scripts(item, clean)
    return found


def _parse_json(data):
    try:
        return json.loads(data)
    except (ValueError, UnicodeDecodeError):
        return None


def has_script(data):
    """Whether one settings file's bytes (JSON, or key = value text such as a G-code's) set post_process."""
    obj = _parse_json(data)
    if isinstance(obj, (dict, list)):
        return _json_scripts(obj)
    return TEXT_POST_PROCESS.search(data) is not None


def _clean_config(data):
    """Return (new bytes, changed) for one settings file: a JSON object, or key = value text."""
    obj = _parse_json(data)
    if isinstance(obj, (dict, list)):
        changed = _json_scripts(obj, clean=True)
        return (json.dumps(obj, indent=4).encode() if changed else data), changed
    new, n = TEXT_POST_PROCESS.subn(rb"\1", data)
    return new, n > 0


def sanitize_3mf(src, dest):
    """Copy a 3MF (or another zip of settings) to dest with every post_process setting emptied.
    Returns True when one was set."""
    changed_any = False
    with zipfile.ZipFile(src) as zin:
        _check_zip(zin, os.path.getsize(src))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        tmp = dest + ".tmp"
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                data = zin.read(info)
                if info.filename.lower().endswith(CONFIG_SUFFIXES):
                    data, changed = _clean_config(data)
                    changed_any |= changed
                zout.writestr(info, data)
    os.replace(tmp, dest)  # after src is closed: src may be dest, and Windows won't replace an open file
    return changed_any


def sanitize_text(src, dest):
    """Copy a settings file or a G-code to dest with post_process emptied, when it sets one.
    Returns True when it did (no copy is written otherwise)."""
    with open(src, "rb") as f:
        data = f.read()
    new, changed = _clean_config(data)
    if changed:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        tmp = dest + ".tmp"
        with open(tmp, "wb") as f:
            f.write(new)
        os.replace(tmp, dest)
    return changed


def _zip_has_script(zf, packed_size, label, depth):
    for info in _check_zip(zf, packed_size):
        low = info.filename.lower()
        if low.endswith(CONFIG_SUFFIXES):
            if has_script(zf.read(info)):
                return f"{label}: {info.filename} sets post_process"
        elif low.endswith(ZIP_SUFFIXES + (".zip",)) and depth < 2:
            data = zf.read(info)
            if zipfile.is_zipfile(io.BytesIO(data)):
                with zipfile.ZipFile(io.BytesIO(data)) as inner:
                    reason = _zip_has_script(inner, len(data), f"{label}/{info.filename}", depth + 1)
                if reason:
                    return reason
    return None


def file_has_script(path):
    """Why loading this file would set a post-processing program, or None. Zips (3MF, bundles,
    archives) are checked entry by entry; anything else is read as settings text."""
    name = os.path.basename(path)
    try:
        if os.path.isdir(path):
            return f"{name} is a folder; load its files one at a time"
        if not os.path.isfile(path):
            return None  # the call fails on its own
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as zf:
                return _zip_has_script(zf, os.path.getsize(path), name, 0)
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size <= SCAN_WHOLE:
                data = f.read()
            else:  # G-code: settings sit in the header and in the block at the end
                data = f.read(8 << 20)
                f.seek(size - (24 << 20))
                data += b"\n" + f.read()
        return f"{name} sets post_process" if has_script(data) else None
    except (OSError, zipfile.BadZipFile, UnsafeArchive) as e:
        return f"{name} could not be checked ({type(e).__name__})"
