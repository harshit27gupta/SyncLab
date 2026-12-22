import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from apk_upload import MAX_APK_BYTES, delete_upload, get_upload, parse_badging, store_upload


class APKUploadTests(unittest.TestCase):
    def test_manifest_parse(self):
        data = "package: name='com.example.app' versionName='1.2'\napplication-label:'Example'\napplication-debuggable\nlaunchable-activity: name='.MainActivity'\n"
        result = parse_badging(data)
        self.assertEqual(result["activity"], "com.example.app/com.example.app.MainActivity")
        self.assertTrue(result["debuggable"])
        self.assertRaises(ValueError, parse_badging, "package: name='bad package'")

    def test_nonlauncher(self):
        self.assertIsNone(parse_badging("package: name='com.example.service'")["activity"])

    def test_upload_bounded_and_id_scoped(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            body = b"synthetic apk bytes"
            meta = {"package": "com.example.app", "activity": None, "debuggable": True}
            with patch("apk_upload.inspect_apk", return_value=meta):
                record = store_upload(
                    io.BytesIO(body), len(body), "../../example.apk", folder, folder
                )
            data, path = get_upload(folder, record["id"])
            self.assertEqual(data["name"], "example.apk")
            self.assertEqual(path.read_bytes(), body)
            self.assertRaises(ValueError, get_upload, folder, "../secret")
            self.assertRaises(
                ValueError, store_upload, io.BytesIO(), MAX_APK_BYTES + 1, "bad.apk", folder, folder
            )
            self.assertRaises(ValueError, store_upload, io.BytesIO(), 3, "not.apk", folder, folder)
            self.assertFalse(list(folder.glob("*.part")))
            delete_upload(folder, record["id"])
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
