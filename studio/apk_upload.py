"""Bounded, local APK ingestion; no extraction or arbitrary filesystem paths."""

import hashlib
import json
import pathlib
import re
import subprocess
import uuid
import zipfile
from urllib.parse import unquote

MAX_APK_BYTES = 200 * 1024 * 1024
MAX_TOTAL_BYTES = 600 * 1024 * 1024
PACKAGE_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+")
ACTIVITY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.\$]*")
ID_RE = re.compile(r"[a-f0-9]{32}")


def parse_badging(output):
    package = re.search(r"^package: name='([^']+)'", output, re.M)
    if not package or not PACKAGE_RE.fullmatch(package.group(1)):
        raise ValueError("Invalid Android package")
    pkg = package.group(1)
    activity = re.search(r"^launchable-activity: name='([^']+)'", output, re.M)
    component = None
    if activity:
        name = activity.group(1)
        if name.startswith("."):
            name = pkg + name
        elif "." not in name:
            name = pkg + "." + name
        if not ACTIVITY_RE.fullmatch(name):
            raise ValueError("Invalid launch activity")
        component = pkg + "/" + name
    version = re.search(r"versionName='([^']*)'", output)
    label = re.search(r"^application-label:'([^']*)'", output, re.M)
    return {
        "package": pkg,
        "activity": component,
        "label": label.group(1)[:100] if label else pkg,
        "version": version.group(1)[:50] if version else None,
        "debuggable": bool(re.search(r"^application-debuggable$", output, re.M)),
    }


def inspect_apk(path, sdk):
    try:
        with zipfile.ZipFile(path) as z:
            entries = z.infolist()
            if len(entries) > 50000 or sum(i.file_size for i in entries) > 1024 * 1024 * 1024:
                raise ValueError("APK archive exceeds inspection limits")
            manifest = z.getinfo("AndroidManifest.xml")
            if manifest.file_size > 4 * 1024 * 1024:
                raise ValueError("Android manifest is too large")
    except (zipfile.BadZipFile, KeyError):
        raise ValueError("Not a valid single Android APK")
    candidates = sorted(
        (sdk / "build-tools").glob("*/aapt"),
        key=lambda p: tuple(int(x) if x.isdigit() else -1 for x in p.parent.name.split(".")),
        reverse=True,
    )
    if not candidates:
        raise RuntimeError("Install Android SDK build-tools (aapt)")
    r = subprocess.run(
        [str(candidates[0]), "dump", "badging", str(path)],
        capture_output=True,
        text=True,
        timeout=40,
    )
    if r.returncode:
        raise ValueError("APK manifest could not be inspected")
    return parse_badging(r.stdout)


def store_upload(stream, size, filename, folder, sdk):
    if size < 1 or size > MAX_APK_BYTES:
        raise ValueError("APK size must be between 1 byte and 200 MiB")
    filename = pathlib.PurePath(unquote(filename)).name
    if not filename.lower().endswith(".apk"):
        raise ValueError("Select a single .apk file")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if sum(p.stat().st_size for p in folder.glob("*.apk")) + size > MAX_TOTAL_BYTES:
        raise ValueError("APK storage limit reached; remove old uploads from Studio")
    ident = uuid.uuid4().hex
    partial = folder / (ident + ".part")
    dest = folder / (ident + ".apk")
    digest = hashlib.sha256()
    remaining = size
    try:
        with partial.open("xb") as f:
            while remaining:
                chunk = stream.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise ValueError("Upload interrupted")
                f.write(chunk)
                digest.update(chunk)
                remaining -= len(chunk)
        meta = {
            **inspect_apk(partial, sdk),
            "id": ident,
            "name": filename[:150],
            "size": size,
            "sha256": digest.hexdigest(),
        }
        partial.replace(dest)
        (folder / (ident + ".json")).write_text(json.dumps(meta, indent=2))
        return meta
    finally:
        partial.unlink(missing_ok=True)


def get_upload(folder, ident):
    if not isinstance(ident, str) or not ID_RE.fullmatch(ident):
        raise ValueError("Invalid upload ID")
    meta = json.loads((folder / (ident + ".json")).read_text())
    path = folder / (ident + ".apk")
    if not path.is_file():
        raise ValueError("APK no longer available")
    return meta, path


def list_uploads(folder):
    records = []
    for p in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            records.append(get_upload(folder, p.stem)[0])
        except (OSError, ValueError):
            pass
    return records


def delete_upload(folder, ident):
    _, path = get_upload(folder, ident)
    path.unlink()
    (folder / (ident + ".json")).unlink()
