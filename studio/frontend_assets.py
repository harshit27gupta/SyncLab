"""Serve the local React build without exposing other repository paths."""

import mimetypes
import re
from pathlib import Path

BUILD_ROOT = Path(__file__).resolve().parents[1] / "frontend" / "dist"
ASSET_PATTERN = re.compile(r"/assets/[a-zA-Z0-9_.-]+")
SETUP_PAGE = b"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>SyncLab Studio Setup</title>
</head>
<body>
  <h1>Build SyncLab Studio</h1>
  <p>The React frontend has not been built. From the repository root, run:</p>
  <pre>npm ci --prefix frontend
npm run build --prefix frontend
python3 studio/server.py</pre>
  <p>After the build, refresh this page. The local engine API remains available.</p>
</body>
</html>
"""


def get_frontend_asset(path, build_root=BUILD_ROOT):
    """Return a bounded (body, status, content-type) response or None."""
    if path == "/":
        target = build_root / "index.html"
        if not target.is_file():
            return SETUP_PAGE, 503, "text/html; charset=utf-8"
        return target.read_bytes(), 200, "text/html; charset=utf-8"

    if not ASSET_PATTERN.fullmatch(path):
        return None

    target = build_root / path.lstrip("/")
    # Vite's generated files are expected to be direct children of assets.
    if target.resolve().parent != (build_root / "assets").resolve():
        return None
    if not target.is_file():
        return None

    content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    if target.suffix == ".js":
        content_type = "text/javascript; charset=utf-8"
    return target.read_bytes(), 200, content_type
