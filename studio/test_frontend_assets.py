"""Local UI asset routing tests."""

import tempfile
import unittest
from pathlib import Path

from frontend_assets import get_frontend_asset


class FrontendAssetTests(unittest.TestCase):
    def test_build_required_page(self):
        with tempfile.TemporaryDirectory() as directory:
            response = get_frontend_asset("/", Path(directory))
            self.assertEqual(response[1], 503)
            self.assertIn(b"npm ci", response[0])

    def test_build_asset_and_traversal_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "index.html").write_text("<html>Studio</html>")
            (root / "assets").mkdir()
            (root / "assets" / "main-a1.js").write_text("console.log('studio')")
            self.assertEqual(get_frontend_asset("/", root)[1], 200)
            self.assertEqual(
                get_frontend_asset("/assets/main-a1.js", root)[2], "text/javascript; charset=utf-8"
            )
            self.assertIsNone(get_frontend_asset("/assets/../index.html", root))
            self.assertIsNone(get_frontend_asset("/api/status", root))


if __name__ == "__main__":
    unittest.main()
